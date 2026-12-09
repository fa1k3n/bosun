#!/bin/sh
# Compile web/input.css into web/app.css with Tailwind's compiler (Fedora does not package it).
# The first run fetches the compiler from npm (npx @tailwindcss/cli); later runs take it from npm's cache.
# Run it after a change of classes in index.html or app.js, and commit web/app.css.
#
# Tailwind finds its own package beside the stylesheet, and npx keeps it in npm's cache, so the stylesheet is
# given on standard input from the folder of the cache that holds it, with the page's files named in full.
# Nothing is written in the repository but web/app.css.
set -eu
cd "$(dirname "$0")"
web=$(pwd)
# shellcheck disable=SC2016 # the inner shell expands them, in the cache
sed "s|@source \"\\./|@source \"$web/|" input.css |
  npx -p @tailwindcss/cli sh -c 'cd "$(dirname "$(command -v tailwindcss)")/../.." && exec tailwindcss -i - -o "$1" --minify' sh "$web/app.css"
