#!/usr/bin/env python3
"""Differential test suite comparing golda-utils against GNU coreutils.

Tests both BusyBox invocation modes:
  1. Subcommand mode:  `<bin> <applet> [args...]`
  2. Symlink mode:     `<tmpdir>/<applet> [args...]` (created via `--install -s`)
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple


EXPECTED_APPLETS = [
    "basename", "cat", "chmod", "cksum", "cp", "cut", "dirname", "echo",
    "false", "head", "id", "ln", "ls", "mkdir", "mv", "nl", "printenv", "pwd",
    "readlink", "rm", "rmdir", "seq", "sleep", "sort", "stat", "tac", "tail",
    "tee", "tr", "true", "truncate", "uname", "uniq", "wc", "whoami", "yes",
]


def run_cmd(
    cmd: List[str],
    *,
    input_bytes: Optional[bytes] = None,
    cwd: Optional[Path] = None,
    env: Optional[dict] = None,
    timeout: float = 10.0,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        cmd,
        input=input_bytes,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


class Suite:
    def __init__(self, binary: Path, link_dir: Path) -> None:
        self.binary = binary.resolve()
        self.link_dir = link_dir
        self.passed = 0
        self.failed = 0

    def gu(self, applet: str, args: List[str], *, symlink: bool = False, **kw) -> subprocess.CompletedProcess[bytes]:
        if symlink:
            cmd = [str(self.link_dir / applet)] + args
        else:
            cmd = [str(self.binary), applet] + args
        return run_cmd(cmd, **kw)

    def gnu(self, applet: str, args: List[str], **kw) -> subprocess.CompletedProcess[bytes]:
        exe = shutil.which(applet)
        if not exe:
            raise RuntimeError(f"GNU tool not found: {applet}")
        return run_cmd([exe] + args, **kw)

    def check(self, name: str, fn: Callable[[], None]) -> None:
        try:
            fn()
            self.passed += 1
            print(f"  PASS  {name}")
        except Exception as exc:
            self.failed += 1
            print(f"  FAIL  {name}: {exc}")

    def assert_eq(self, got, exp, msg: str = "") -> None:
        if got != exp:
            raise AssertionError(f"{msg}\n    got: {got!r}\n    exp: {exp!r}")

    def diff(
        self,
        applet: str,
        args: List[str],
        *,
        input_bytes: Optional[bytes] = None,
        cwd: Optional[Path] = None,
        env: Optional[dict] = None,
        check_stdout: bool = True,
        check_rc: bool = True,
        symlink: bool = False,
        strip_stderr: bool = True,
    ) -> None:
        g_res = self.gu(applet, args, symlink=symlink, input_bytes=input_bytes, cwd=cwd, env=env)
        n_res = self.gnu(applet, args, input_bytes=input_bytes, cwd=cwd, env=env)
        if check_rc:
            self.assert_eq(g_res.returncode, n_res.returncode, f"{applet} {args} returncode (stderr={g_res.stderr!r})")
        if check_stdout:
            self.assert_eq(g_res.stdout, n_res.stdout, f"{applet} {args} stdout")
        if not strip_stderr:
            self.assert_eq(g_res.stderr, n_res.stderr, f"{applet} {args} stderr")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bin", required=True, help="Path to golda-utils executable")
    args = parser.parse_args()

    binary = Path(args.bin).resolve()
    if not binary.is_file():
        print(f"error: binary not found: {binary}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="golda_utils_test_") as td:
        root = Path(td)
        link_dir = root / "links"
        link_dir.mkdir()
        work = root / "work"
        work.mkdir()

        s = Suite(binary, link_dir)

        # Multicall dispatch & --install -s
        def test_multicall():
            r_list = run_cmd([str(binary), "--list"])
            s.assert_eq(r_list.returncode, 0, "--list rc")
            listed = r_list.stdout.decode().strip().splitlines()
            s.assert_eq(listed, EXPECTED_APPLETS, "--list applets")

            r_inst = run_cmd([str(binary), "--install", "-s", str(link_dir)])
            s.assert_eq(r_inst.returncode, 0, f"--install -s failed: {r_inst.stderr!r}")
            for app in EXPECTED_APPLETS:
                p = link_dir / app
                assert p.is_symlink(), f"missing symlink {p}"

            r_miss = run_cmd([str(binary), "no_such_applet"])
            s.assert_eq(r_miss.returncode, 127, "unknown applet rc")

        s.check("multicall (--list, --install -s, unknown)", test_multicall)

        # Prepare test fixtures
        sample = work / "sample.txt"
        sample.write_bytes(b"banana\napple\n\ncherry\t1\ndate\napple\n")
        nums = work / "nums.txt"
        nums.write_bytes(b"10\n2\n-5\n100\n0\n2\n-10\n3.5\n3.12\n")
        kv = work / "kv.txt"
        kv.write_bytes(b"b:20\na:3\nc:100\na:1\nd:2\n")
        binfile = work / "bin.dat"
        binfile.write_bytes(bytes([0, 1, 9, 10, 31, 32, 65, 127, 128, 255, 10]))
        no_nl = work / "nonl.txt"
        no_nl.write_bytes(b"alpha\nbeta\ngamma")
        f2 = work / "f2.txt"
        f2.write_bytes(b"one two three\nfour five\n")

        # 1-10: trivial
        s.check("true & false", lambda: (
            s.diff("true", []),
            s.diff("true", ["ignored", "args"], symlink=True),
            s.diff("false", []),
            s.diff("false", ["ignored"], symlink=True),
        ))

        def test_yes():
            p = subprocess.Popen([str(binary), "yes", "hi", "there"], stdout=subprocess.PIPE)
            try:
                head_out = b"".join(p.stdout.readline() for _ in range(5))
            finally:
                p.kill()
                p.wait(timeout=5)
            s.assert_eq(head_out, b"hi there\n" * 5, "yes custom")

        s.check("yes", test_yes)

        s.check("echo (-n, -e, -E, \\0NNN, \\xHH, \\c, symlink)", lambda: (
            s.diff("echo", ["hello", "world"]),
            s.diff("echo", ["-n", "hello", "world"], symlink=True),
            s.diff("echo", ["-e", r"a\tb\nc\a\b\f\r\v\e\\"]),
            s.diff("echo", ["-e", r"\0101\x42\x43\cIGNORED"]),
            s.diff("echo", ["-eE", r"a\nb"]),
            s.diff("echo", ["-ne", r"ok\n"]),
            s.diff("echo", ["--", "foo"]),
            s.diff("echo", ["-z", "foo"]),
        ))

        s.check("pwd (-P, -L, symlink)", lambda: (
            s.diff("pwd", [], cwd=work),
            s.diff("pwd", ["-P"], cwd=work, symlink=True),
            s.diff("pwd", ["-L"], cwd=work),
        ))

        s.check("basename (basic, suffix, -a, -s, -z)", lambda: (
            s.diff("basename", ["/usr/local/bin/ls"]),
            s.diff("basename", ["/a/b/c.txt", ".txt"]),
            s.diff("basename", ["///"]),
            s.diff("basename", ["/"]),
            s.diff("basename", ["-a", "/a/x.c", "/b/y.c"], symlink=True),
            s.diff("basename", ["-s", ".c", "/a/x.c", "/b/y.c"]),
            s.diff("basename", ["-z", "/a/b"]),
        ))

        s.check("dirname (basic, multi, -z)", lambda: (
            s.diff("dirname", ["/usr/bin/sort"]),
            s.diff("dirname", ["stdio.h"]),
            s.diff("dirname", ["/"]),
            s.diff("dirname", ["///a///b///"]),
            s.diff("dirname", ["-z", "/a/b", "c"], symlink=True),
        ))

        def test_printenv():
            env = dict(os.environ, GOLDA_TEST_KEY="hello_42")
            s.diff("printenv", ["GOLDA_TEST_KEY"], env=env)
            s.diff("printenv", ["GOLDA_TEST_KEY", "MISSING_XYZ_999"], env=env)
            s.diff("printenv", ["-0", "GOLDA_TEST_KEY"], env=env, symlink=True)

        s.check("printenv", test_printenv)

        s.check("uname (-s, -n, -r, -v, -m, -o, -a)", lambda: (
            s.diff("uname", []),
            s.diff("uname", ["-s", "-n", "-r", "-m"], symlink=True),
            s.diff("uname", ["-v"]),
            s.diff("uname", ["-o"]),
            s.diff("uname", ["-a"]),
        ))

        def test_sleep():
            t0 = time.monotonic()
            r = s.gu("sleep", ["0.05", "0.02"])
            dt = time.monotonic() - t0
            s.assert_eq(r.returncode, 0, "sleep rc")
            assert dt >= 0.05, f"sleep returned too early: {dt:.3f}s"
            r_bad = s.gu("sleep", ["abc"])
            s.assert_eq(r_bad.returncode, 1, "sleep invalid rc")

        s.check("sleep (fractional & multi-arg)", test_sleep)

        # 11-18: text_basic
        s.check("cat (raw, -n, -b, -s, -E, -T, -A, -v, multi)", lambda: (
            s.diff("cat", [str(sample)]),
            s.diff("cat", ["-n", str(sample)], symlink=True),
            s.diff("cat", ["-b", str(sample)]),
            s.diff("cat", ["-s", str(work / "sample.txt")], input_bytes=b"a\n\n\n\nb\n"),
            s.diff("cat", ["-s"], input_bytes=b"a\n\n\n\nb\n"),
            s.diff("cat", ["-E", str(sample)]),
            s.diff("cat", ["-T", str(sample)]),
            s.diff("cat", ["-A", str(binfile)]),
            s.diff("cat", [str(no_nl), str(f2)]),
        ))

        s.check("head (-n, -n -K, -c, -c -K, -q, -v, -z, legacy)", lambda: (
            s.diff("head", ["-n", "3", str(sample)]),
            s.diff("head", ["-3", str(sample)], symlink=True),
            s.diff("head", ["-n", "-2", str(sample)]),
            s.diff("head", ["-n", "-1", str(no_nl)]),
            s.diff("head", ["-c", "7", str(sample)]),
            s.diff("head", ["-c", "-5", str(sample)]),
            s.diff("head", ["-n", "2", str(sample), str(f2)]),
            s.diff("head", ["-q", "-n", "2", str(sample), str(f2)]),
            s.diff("head", ["-v", "-n", "1", str(f2)]),
            s.diff("head", ["-z", "-n", "2"], input_bytes=b"a\0b\0c\0"),
        ))

        s.check("tail (-n, -n +K, -c, -c +K, -q, -v, -z, pipe)", lambda: (
            s.diff("tail", ["-n", "2", str(sample)]),
            s.diff("tail", ["-n", "0", str(sample)]),
            s.diff("tail", ["-n", "+3", str(sample)], symlink=True),
            s.diff("tail", ["-n", "+0", str(sample)]),
            s.diff("tail", ["-c", "6", str(sample)]),
            s.diff("tail", ["-c", "+5", str(sample)]),
            s.diff("tail", ["-n", "2"], input_bytes=b"1\n2\n3\n4\n5\n"),
            s.diff("tail", ["-n", "2", str(no_nl)]),
            s.diff("tail", ["-n", "1", str(sample), str(f2)]),
            s.diff("tail", ["-z", "-n", "2"], input_bytes=b"a\0b\0c\0"),
        ))

        s.check("wc (default, -l, -w, -c, -m, -L, multi, stdin)", lambda: (
            s.diff("wc", [], input_bytes=b"hello world\nfoo\tbar\n"),
            s.diff("wc", ["-l", str(sample)], symlink=True),
            s.diff("wc", ["-w", str(f2)]),
            s.diff("wc", ["-c", str(sample)]),
            s.diff("wc", ["-m"], input_bytes="héllo\n".encode("utf-8")),
            s.diff("wc", ["-L"], input_bytes=b"a\tb\nshort\n"),
            s.diff("wc", [str(sample), str(f2)]),
        ))

        def test_tee():
            t1 = work / "tee1.txt"
            t2 = work / "tee2.txt"
            r = s.gu("tee", [str(t1), str(t2)], input_bytes=b"abc\n")
            s.assert_eq(r.returncode, 0)
            s.assert_eq(r.stdout, b"abc\n")
            s.assert_eq(t1.read_bytes(), b"abc\n")
            s.assert_eq(t2.read_bytes(), b"abc\n")
            r2 = s.gu("tee", ["-a", str(t1)], input_bytes=b"def\n", symlink=True)
            s.assert_eq(r2.returncode, 0)
            s.assert_eq(t1.read_bytes(), b"abc\ndef\n")

        s.check("tee (multi & -a)", test_tee)

        s.check("nl (-ba, -bt, -n ln/rn/rz, -w, -s, -v, -i)", lambda: (
            s.diff("nl", [str(sample)]),
            s.diff("nl", ["-ba", str(sample)], symlink=True),
            s.diff("nl", ["-n", "ln", "-w", "4", "-s", ": ", str(f2)]),
            s.diff("nl", ["-n", "rz", "-w", "3", "-v", "10", "-i", "5", str(f2)]),
        ))

        s.check("cksum (POSIX CRC-32)", lambda: (
            s.diff("cksum", [], input_bytes=b""),
            s.diff("cksum", [], input_bytes=b"123456789"),
            s.diff("cksum", [str(sample), str(binfile)], symlink=True),
        ))

        s.check("seq (1/2/3 args, decimal, neg, -w, -s)", lambda: (
            s.diff("seq", ["5"]),
            s.diff("seq", ["3", "7"]),
            s.diff("seq", ["1", "2", "10"]),
            s.diff("seq", ["5", "-1", "1"]),
            s.diff("seq", ["0", "0.25", "1"]),
            s.diff("seq", ["-w", "8", "12"], symlink=True),
            s.diff("seq", ["-s", ", ", "1", "4"]),
        ))

        # 19-23: text_proc
        s.check("cut (-b, -c, -f, -d, -s, --complement, --output-delimiter)", lambda: (
            s.diff("cut", ["-b", "1-3,6-", str(sample)]),
            s.diff("cut", ["-d:", "-f2", str(kv)], symlink=True),
            s.diff("cut", ["-d:", "-f1,2", "--output-delimiter==>", str(kv)]),
            s.diff("cut", ["-d:", "-f1", "-s"], input_bytes=b"no_delim\na:b\n"),
            s.diff("cut", ["-d:", "-f2", "--complement", str(kv)]),
            s.diff("cut", ["-c", "-4"], input_bytes=b"abcdef\nxy\n"),
        ))

        s.check("tr (translate, -d, -s, -c, -t, POSIX classes, repeat)", lambda: (
            s.diff("tr", ["a-z", "A-Z"], input_bytes=b"Hello, World!\n"),
            s.diff("tr", ["-d", "0-9"], input_bytes=b"a1b2c3\n", symlink=True),
            s.diff("tr", ["-s", " "], input_bytes=b"a   b  c\n"),
            s.diff("tr", ["-cs", "[:alnum:]", "\n"], input_bytes=b"foo, bar!! baz."),
            s.diff("tr", ["[:lower:]", "[:upper:]"], input_bytes=b"golda67\n"),
            s.diff("tr", ["-t", "abcde", "XY"], input_bytes=b"abcdef\n"),
        ))

        s.check("uniq (-c, -d, -D, -u, -i, -f, -s, -w, out file)", lambda: (
            s.diff("uniq", [], input_bytes=b"a\na\nb\nc\nc\nc\nd\n"),
            s.diff("uniq", ["-c"], input_bytes=b"a\na\nb\nc\nc\nc\nd\n"),
            s.diff("uniq", ["-d"], input_bytes=b"a\na\nb\nc\nc\n"),
            s.diff("uniq", ["-D"], input_bytes=b"a\na\nb\nc\nc\n"),
            s.diff("uniq", ["-u"], input_bytes=b"a\na\nb\nc\nc\n"),
            s.diff("uniq", ["-i"], input_bytes=b"Foo\nfoo\nbar\n", symlink=True),
            s.diff("uniq", ["-f", "1"], input_bytes=b"1 apple\n2 apple\n3 pear\n"),
            s.diff("uniq", ["-s", "2", "-w", "3"], input_bytes=b"11abcX\n22abcY\n33abdZ\n"),
        ))

        s.check("tac (default, -s, -b, nonl)", lambda: (
            s.diff("tac", [str(sample)]),
            s.diff("tac", [str(no_nl)]),
            s.diff("tac", ["-s", ":", "-b"], input_bytes=b":a:b:c", symlink=True),
            s.diff("tac", ["-s", ","], input_bytes=b"1,2,3,"),
        ))

        s.check("sort (lex, -r, -n, -f, -u, -c, -t/-k, -h, -b, -o)", lambda: (
            s.diff("sort", [str(sample)]),
            s.diff("sort", ["-r", str(sample)]),
            s.diff("sort", ["-n", str(nums)], symlink=True),
            s.diff("sort", ["-nr", str(nums)]),
            s.diff("sort", ["-u"], input_bytes=b"b\na\nb\nc\na\n"),
            s.diff("sort", ["-f"], input_bytes=b"b\nA\na\nB\n"),
            s.diff("sort", ["-c"], input_bytes=b"a\nb\nc\n"),
            s.diff("sort", ["-c"], input_bytes=b"b\na\n"),
            s.diff("sort", ["-t:", "-k2,2n", str(kv)]),
            s.diff("sort", ["-h"], input_bytes=b"2K\n1M\n512\n3G\n100K\n"),
            s.diff("sort", ["-b"], input_bytes=b"  b\na\n   c\n"),
        ))

        def test_sort_inplace():
            sf = work / "inplace.txt"
            sf.write_bytes(b"z\na\nm\n")
            r = s.gu("sort", ["-o", str(sf), str(sf)])
            s.assert_eq(r.returncode, 0)
            s.assert_eq(sf.read_bytes(), b"a\nm\nz\n")

        s.check("sort -o in-place", test_sort_inplace)

        # 24-31: fs_ops
        def test_mkdir_rmdir_rm():
            d = work / "tree" / "a" / "b"
            s.assert_eq(s.gu("mkdir", ["-p", "-m", "755", str(d)]).returncode, 0)
            assert d.is_dir()
            # Re-running mkdir -p succeeds
            s.assert_eq(s.gu("mkdir", ["-p", str(d)]).returncode, 0)
            # Honest rejection of suid/sticky > 0777
            r_suid = s.gu("mkdir", ["-m", "1777", str(work / "sticky_dir")])
            s.assert_eq(r_suid.returncode, 1, "mkdir > 0777 must fail honestly")
            s.assert_eq(s.gu("rmdir", ["-p", "tree/a/b"], cwd=work).returncode, 0)
            assert not (work / "tree").exists()

            d2 = work / "rm_tree" / "sub"
            d2.mkdir(parents=True)
            (d2 / "f1").write_text("x")
            (work / "rm_tree" / "f2").write_text("y")
            s.assert_eq(s.gu("rm", ["-rf", str(work / "rm_tree")], symlink=True).returncode, 0)
            assert not (work / "rm_tree").exists()
            s.assert_eq(s.gu("rm", ["-rf", str(work / "nonexistent_xyz")]).returncode, 0)

        s.check("mkdir, rmdir, rm", test_mkdir_rmdir_rm)

        def test_ln_readlink():
            tgt = work / "target.txt"
            tgt.write_text("hello")
            hl = work / "hard.txt"
            sl = work / "sym.txt"
            s.assert_eq(s.gu("ln", [str(tgt), str(hl)]).returncode, 0)
            s.assert_eq(hl.stat().st_ino, tgt.stat().st_ino)
            s.assert_eq(s.gu("ln", ["-sf", str(tgt), str(sl)], symlink=True).returncode, 0)
            s.diff("readlink", [str(sl)])
            s.diff("readlink", ["-f", str(sl)])
            s.diff("readlink", ["-e", str(work / "missing_xyz")])
            s.diff("readlink", ["-m", str(work / "a" / ".." / "b" / "c")])

        s.check("ln & readlink (-f, -e, -m)", test_ln_readlink)

        def test_chmod():
            cf = work / "cm.txt"
            cf.write_text("mode")
            s.assert_eq(s.gu("chmod", ["640", str(cf)]).returncode, 0)
            s.assert_eq(stat.S_IMODE(cf.stat().st_mode), 0o640)
            s.assert_eq(s.gu("chmod", ["u+x,o-r", str(cf)], symlink=True).returncode, 0)
            s.assert_eq(stat.S_IMODE(cf.stat().st_mode), 0o740)
            r_suid = s.gu("chmod", ["4755", str(cf)])
            s.assert_eq(r_suid.returncode, 1, "chmod suid > 0777 must fail honestly")

        s.check("chmod (octal, symbolic, >0777 cap)", test_chmod)

        def test_truncate():
            tf = work / "tr.dat"
            s.assert_eq(s.gu("truncate", ["-s", "100", str(tf)]).returncode, 0)
            s.assert_eq(tf.stat().st_size, 100)
            s.assert_eq(s.gu("truncate", ["-s", "+50", str(tf)], symlink=True).returncode, 0)
            s.assert_eq(tf.stat().st_size, 150)
            s.assert_eq(s.gu("truncate", ["-s", "1K", str(tf)]).returncode, 0)
            s.assert_eq(tf.stat().st_size, 1024)
            s.assert_eq(s.gu("truncate", ["-c", "-s", "10", str(work / "nope.dat")]).returncode, 0)
            assert not (work / "nope.dat").exists()

        s.check("truncate (-s, +N, K, -c)", test_truncate)

        def test_cp_mv():
            srcd = work / "cpsrc"
            (srcd / "sub").mkdir(parents=True)
            (srcd / "sub" / "a.txt").write_text("alpha")
            os.symlink("a.txt", srcd / "sub" / "lnk")
            dstd = work / "cpdst"
            s.assert_eq(s.gu("cp", ["-ra", str(srcd), str(dstd)]).returncode, 0)
            s.assert_eq((dstd / "sub" / "a.txt").read_text(), "alpha")
            assert (dstd / "sub" / "lnk").is_symlink()
            # cp without -r refuses dir
            s.assert_eq(s.gu("cp", [str(srcd), str(work / "badcopy")]).returncode, 1)
            # mv
            mvd = work / "mvdst"
            s.assert_eq(s.gu("mv", [str(dstd), str(mvd)], symlink=True).returncode, 0)
            assert not dstd.exists() and (mvd / "sub" / "a.txt").is_file()

        s.check("cp (-ra) & mv", test_cp_mv)

        # 32-36: fs_info
        def test_ls():
            ld = work / "lsdir"
            ld.mkdir()
            (ld / "b.txt").write_text("bb")
            (ld / "a.txt").write_text("aaaa")
            (ld / ".hidden").write_text("h")
            (ld / "sub").mkdir()
            s.diff("ls", ["-1", str(ld)])
            s.diff("ls", ["-a", "-1", str(ld)], symlink=True)
            s.diff("ls", ["-A", "-1", str(ld)])
            s.diff("ls", ["-r", "-1", str(ld)])
            s.diff("ls", ["-S", "-1", str(ld)])
            s.diff("ls", ["-F", "-1", str(ld)])
            rl = s.gu("ls", ["-la", str(ld)])
            s.assert_eq(rl.returncode, 0)
            out = rl.stdout.decode()
            assert "total " in out and "a.txt" in out and ".hidden" in out, f"ls -la: {out!r}"

        s.check("ls (-1, -a, -A, -r, -S, -F, -la)", test_ls)

        s.check("stat (-c format, --printf, -t)", lambda: (
            s.diff("stat", ["-c", "%n %s %a %F %h %i %u %g %Y", str(sample)]),
            s.diff("stat", ["--printf", "%s:%a\\n", str(sample)], symlink=True),
            s.diff("stat", ["-c", "%A", str(sample)]),
        ))

        s.check("id & whoami", lambda: (
            s.diff("id", []),
            s.diff("id", ["-u"]),
            s.diff("id", ["-un"], symlink=True),
            s.diff("id", ["-g"]),
            s.diff("id", ["-G"]),
            s.diff("whoami", [], symlink=True),
        ))

        print(f"\nSummary: {s.passed} passed, {s.failed} failed")
        return 1 if s.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
