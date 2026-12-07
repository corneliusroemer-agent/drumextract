# Publishing DrumExtract on GitHub Pages

Nothing has been pushed or published. These are the steps for you to run from your own machine once you have reviewed `docs/`.

## Open decisions (answer before step 1)

1. **Project and repo name.** The site will live at `https://<user>.github.io/<repo>/`. All paths in `docs/` are relative, so any name works.
2. **Code licence.** MIT suggested for the code in this repo. It does not change the model licences below.
3. **ADTOF non-commercial constraint.** The ADTOF weights (and the whole ADTOF repo) are CC BY-NC-SA 4.0. While the site uses them it must stay non-commercial: no ads, no paid tier, no sponsorship placement on the page. The converted ONNX file is an adaptation and must itself be marked CC BY-NC-SA 4.0. Accept, or replace ADTOF before launch.
4. **Demo tracks.** Candidates prepared: Delay Rock, C-Funk, Surf Shimmy, AcidJazz (Kevin MacLeod, CC BY 3.0) and Everyone (Loyalty Freak Music, CC0). Pick 3–5.
5. **Where the model weights are served from** (`docs/config.json`, see below). Same-origin `docs/models/` (simplest, no third-party request) or a Hugging Face model repo that you create (keeps the 100 GB/month Pages bandwidth for the site itself and keeps big binaries out of git history).
6. **GitHub Actions.** Branch-based Pages is deployed by a GitHub-managed Actions workflow (`pages-build-deployment`). With Actions fully disabled on the repo the site is never built and stays 404 with no error. Decide between step 4a (recommended: Actions on, but restricted to GitHub-owned actions, no workflow files in the repo) and keeping Actions off and hosting elsewhere.

## Steps

Replace `OWNER` and `REPO`. Needs `gh` logged in as OWNER (`gh auth status`).

### 0. Check the build locally

```sh
python -m http.server 8766 --bind 127.0.0.1 --directory docs   # no special headers, like Pages
```

Open `http://127.0.0.1:8766/`: the demo tracks play, the page reloads once on the first visit (isolation service worker) and then shows the backend (WebGPU / WASM, threads). `docs/.nojekyll` must exist. No file in `docs/` may be over 100 MiB:

```sh
find docs -type f -size +50M -exec ls -l {} \;     # >50 MiB: push warns; >100 MiB: push is rejected
du -sh docs                                         # published site limit 1 GB
```

### 1. Create an empty repo

Web: github.com → New repository → name REPO, Public, **no** README/licence/.gitignore (keeps the first push a plain fast-forward). Or:

```sh
gh repo create OWNER/REPO --public --description "Drum transcription in your browser"
```

### 2. Disable Actions before the first push

Web: repo → Settings → Actions → General → "Actions permissions" → **Disable actions** → Save. Or:

```sh
gh api -X PUT repos/OWNER/REPO/actions/permissions -F enabled=false
gh api repos/OWNER/REPO/actions/permissions          # expect {"enabled":false}
```

The repo has no `.github/workflows/`; check with `git ls-files .github` (expect no output).

### 3. Push

```sh
git remote add origin git@github.com:OWNER/REPO.git
git push -u origin main
```

Model files are plain git blobs: Git LFS files are not served by Pages. Every model version you commit stays in the history (the repo should stay under 1 GB), so update weights rarely or serve them from Hugging Face.

### 4. Enable Pages from `main` `/docs`

Web: Settings → Pages → Build and deployment → Source: **Deploy from a branch** → Branch `main`, folder `/docs` → Save. Or:

```sh
gh api -X POST repos/OWNER/REPO/pages --input - <<'EOF'
{"build_type": "legacy", "source": {"branch": "main", "path": "/docs"}}
EOF
```

### 4a. Let the Pages build run (Actions restricted, not open)

With Actions disabled the build is queued and never runs. Turn Actions on but allow only GitHub-owned actions (the managed Pages workflow uses `actions/checkout`, `actions/upload-pages-artifact`, `actions/deploy-pages`), with read-only default token permissions:

```sh
gh api -X PUT repos/OWNER/REPO/actions/permissions -F enabled=true -f allowed_actions=selected
gh api -X PUT repos/OWNER/REPO/actions/permissions/selected-actions --input - <<'EOF'
{"github_owned_allowed": true, "verified_allowed": false, "patterns_allowed": []}
EOF
gh api -X PUT repos/OWNER/REPO/actions/permissions/workflow -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
gh api -X POST repos/OWNER/REPO/pages/builds                 # trigger the first build
gh api repos/OWNER/REPO/pages/builds/latest --jq '.status'   # building -> built (about 1 min)
```

Web equivalent: Settings → Actions → General → "Allow OWNER, and select non-OWNER, actions and reusable workflows" → tick only "Allow actions created by GitHub" → Save; Workflow permissions → "Read repository contents and packages permissions".

Not verified here (no repo was created): that the managed `pages-build-deployment` run is allowed under "GitHub-owned only". If the build still does not start, set `allowed_actions=all` for the build, then back.

### 5. Check the URL

```sh
curl -sI https://OWNER.github.io/REPO/ | head -1                         # HTTP/2 200
curl -sI https://OWNER.github.io/REPO/coi-serviceworker.js | grep -i content-type   # application/javascript
curl -sI https://OWNER.github.io/REPO/vendor/ort/ort-wasm-simd-threaded.wasm | grep -i -E 'content-type|content-encoding'   # application/wasm, gzip
```

In a browser: first visit reloads once; the page shows "isolated, N threads"; DevTools console `crossOriginIsolated` → `true`. Then `?nocoi` must still work, single-threaded. Pages caches for 10 minutes (`cache-control: max-age=600`), so a push can take up to ~10 minutes to show everywhere.

### Updating and taking down

- Update: commit to `main`, push; Pages rebuilds (soft limit 10 builds/hour).
- Changed model weights: rebuild `docs/models/manifest.json` (`make_manifest.py`); new sha256 = new cache key, old copies are evicted on the visitor's next run.
- Take down: `gh api -X DELETE repos/OWNER/REPO/pages`.

## Model hosting config

`docs/config.json`:

```json
{ "modelBase": "models/" }
```

or, with Demucs on Hugging Face pinned to a commit (never `main`, so a later upload cannot change what visitors run without a manifest change):

```json
{
  "modelBase": "models/",
  "fileBases": { "htdemucs_2s_fp16.onnx": "https://huggingface.co/OWNER/drumextract-models/resolve/<40-hex commit>/" }
}
```

`docs/models/manifest.json` always lists every model with size and sha256, also those served from Hugging Face; `make_manifest.py docs/models --hf OWNER/drumextract-models@<commit>` checks the Hugging Face copies against it.
