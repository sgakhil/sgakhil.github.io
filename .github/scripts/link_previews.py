# Fills in titles, images and sources for the links in links.txt.
# Runs by itself whenever links.txt changes; nothing to do by hand.
name: Link previews

on:
  push:
    paths:
      - links.txt
  workflow_dispatch:   # also lets you run it from the Actions tab

permissions:
  contents: write

concurrency:
  group: link-previews
  cancel-in-progress: false

jobs:
  previews:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Fetch link details
        run: python .github/scripts/link_previews.py
      - name: Save them
        run: |
          if git diff --quiet -- assets/links.json && git ls-files --error-unmatch assets/links.json >/dev/null 2>&1; then
            echo "Nothing new."
            exit 0
          fi
          git config user.name "github-actions[bot]"
          git config user.email "41898299+github-actions[bot]@users.noreply.github.com"
          git add assets/links.json
          git commit -m "Update link previews"
          git push
