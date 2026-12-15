#!/bin/sh
# Builds paper/report.pdf (pdfLaTeX + BibTeX via latexmk, shell escape off) and, if poppler is
# installed, page previews in previews/. Needs a TeX Live with latexmk on PATH.
set -e
cd "$(dirname "$0")/paper"
latexmk -pdf -no-shell-escape -interaction=nonstopmode report.tex >/dev/null 2>&1 || true
grep -E "^! |Overfull|undefined" report.log | sort | uniq -c | head -20 || true
if command -v pdfinfo >/dev/null; then pdfinfo report.pdf | grep Pages; fi
if command -v pdftoppm >/dev/null; then
  mkdir -p ../previews; rm -f ../previews/report-*.png
  pdftoppm -r "${DPI:-110}" -png report.pdf ../previews/report
fi
latexmk -c report.tex >/dev/null 2>&1 || true
