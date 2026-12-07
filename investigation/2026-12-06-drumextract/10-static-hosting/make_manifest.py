"""Write models/manifest.json (size + sha256 per file) for modelcache.js.

usage: python make_manifest.py DIR [--out DIR/manifest.json] [--hf USER/REPO@REV]
  DIR     directory with the model files (*.onnx, *.bin, *.json except manifest.json)
  --hf    also check each file against the Hugging Face copy: HEAD .../resolve/REV/<name> must
          report X-Linked-Size and X-Linked-Etag (= sha256 for LFS/Xet files) equal to the local file.
"""
import argparse, hashlib, json, pathlib, sys, urllib.request


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def hf_head(repo, rev, name):
    url = f"https://huggingface.co/{repo}/resolve/{rev}/{name}"
    op = urllib.request.build_opener(NoRedirect)
    try:
        r = op.open(urllib.request.Request(url, method="HEAD"))
        h = r.headers
    except urllib.error.HTTPError as e:  # 302/307 land here because redirects are not followed
        h = e.headers
    return h.get("X-Linked-Size") or h.get("Content-Length"), (h.get("X-Linked-Etag") or h.get("ETag") or "").strip('"')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--out")
    ap.add_argument("--hf")
    a = ap.parse_args()
    d = pathlib.Path(a.dir)
    files = {}
    for p in sorted(d.iterdir()):
        if p.is_file() and p.name != "manifest.json" and p.suffix in (".onnx", ".bin", ".json", ".data", ".ort"):
            files[p.name] = {"size": p.stat().st_size, "sha256": sha256(p)}
            if p.stat().st_size > 100 * 1024 * 1024:
                print(f"WARNING {p.name}: over GitHub's 100 MiB per-file limit, push will be rejected", file=sys.stderr)
            elif p.stat().st_size > 50 * 1024 * 1024:
                print(f"note {p.name}: over 50 MiB, git push prints a warning", file=sys.stderr)
    bad = 0
    if a.hf:
        repo, _, rev = a.hf.partition("@")
        for n, f in files.items():
            size, etag = hf_head(repo, rev or "main", n)
            ok = str(f["size"]) == str(size) and (etag == f["sha256"] or len(etag) != 64)
            bad += not ok
            print(f"{'ok ' if ok else 'BAD'} {n} local {f['size']} {f['sha256'][:12]} hf {size} {etag[:12]}", file=sys.stderr)
    out = pathlib.Path(a.out) if a.out else d / "manifest.json"
    out.write_text(json.dumps({"version": 1, "files": files}, indent=1) + "\n")
    print(f"wrote {out}: {len(files)} files, {sum(f['size'] for f in files.values())} bytes", file=sys.stderr)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
