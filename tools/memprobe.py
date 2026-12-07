"""Memory of a Chrome process tree on macOS: phys_footprint per process (what Activity Monitor and
Chrome's task manager show as "Memory footprint"), grouped by process type.

    probe = ChromeMem(profile_dir)      # the --user-data-dir of a Playwright persistent context
    s = probe.sample()                  # {"renderer": MB, "gpu-process": MB, ..., "total": MB}
"""
import ctypes, struct, subprocess

_lib = ctypes.CDLL("/usr/lib/libproc.dylib")
_buf = ctypes.create_string_buffer(512)


def footprint_mb(pid):
    """ri_phys_footprint from proc_pid_rusage(RUSAGE_INFO_V2); None if the process is gone."""
    if _lib.proc_pid_rusage(int(pid), 2, _buf) != 0:
        return None
    return struct.unpack_from("Q", _buf.raw, 72)[0] / 1e6


class ChromeMem:
    def __init__(self, profile_dir):
        self.marker = f"--user-data-dir={profile_dir}"
        self.peak = {}

    def procs(self):
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True).stdout
        rows = []
        for line in out.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) == 3:
                rows.append((int(parts[0]), int(parts[1]), parts[2]))
        roots = [pid for pid, _, cmd in rows if self.marker in cmd and "--type=" not in cmd]
        keep, frontier = {}, set(roots)
        while frontier:
            nxt = set()
            for pid, ppid, cmd in rows:
                if (pid in frontier) and pid not in keep:
                    keep[pid] = cmd
                if ppid in frontier and pid not in keep and pid not in frontier:
                    nxt.add(pid)
            frontier = nxt - set(keep)
        return keep

    @staticmethod
    def kind(cmd):
        if "--type=" not in cmd:
            return "browser"
        t = cmd.split("--type=", 1)[1].split()[0]
        if t == "utility" and "--utility-sub-type=" in cmd:
            t = "utility:" + cmd.split("--utility-sub-type=", 1)[1].split()[0].split(".")[-1]
        return t

    def sample(self):
        by = {}
        for pid, cmd in self.procs().items():
            mb = footprint_mb(pid)
            if mb is None:
                continue
            k = self.kind(cmd)
            by[k] = by.get(k, 0.0) + mb
        by["total"] = sum(by.values())
        for k, v in by.items():
            self.peak[k] = max(self.peak.get(k, 0.0), v)
        return by
