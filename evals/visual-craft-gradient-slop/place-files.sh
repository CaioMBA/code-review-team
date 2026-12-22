#!/usr/bin/env bash
# base/ is committed on main; files/ is committed on feature/landing-refresh (checked out).
set -eu
src="$(cd "$(dirname "$0")" && pwd)"
git init -q
git checkout -q -b main
git config user.email dev@example.com
git config user.name dev
cp -R "$src/base/." .
git add -A
git commit -q -m "landing page"
git checkout -q -b feature/landing-refresh
cp -R "$src/files/." .
git add -A
git commit -q -m "landing page refresh"
