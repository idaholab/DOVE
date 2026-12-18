# DOVE Documentation

This directory holds the [Sphinx](https://www.sphinx-doc.org/) source for the DOVE docs.

## Build locally

From this `docs/` directory (after `uv sync` from the repo root):

```bash
uv run make html
```

Then open `build/html/index.html` in a browser.

The public site at <https://idaholab.github.io/DOVE> only redeploys on a tagged release, so branch changes won't appear online until merged and released.

See the [Developer Reference](source/references/developer.md) for the full contributor guide.
