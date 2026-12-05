# Releasing KeepDAG

KeepDAG's version lives in one place: the `VERSION` file at the repository root (one line,
`X.Y.Z`, [Semantic Versioning](https://semver.org/spec/v2.0.0.html)). `actl version` prints it as
its first line (`version=X.Y.Z`). A release is a git tag `vX.Y.Z` on a commit of `main` whose
`VERSION` says `X.Y.Z`; the GitHub release is made from that tag by
`.github/workflows/release.yml`.

## Steps

1. **Bump the version.** On a change that will land on `main`:
   - write the new version into `VERSION`;
   - in `CHANGELOG.md`, move the entries under `## [Unreleased]` into a new section
     `## [X.Y.Z] - YYYY-MM-DD` (the date of the tag), leave an empty `## [Unreleased]` above it,
     and update the comparison links at the bottom.
2. **CI green on `main`.** Wait until `.github/workflows/ci.yml` has passed on the `main` commit
   that carries the bump (every matrix entry: the oldest supported Python and 3.13). Do not tag a
   red or unfinished commit.
3. **Tag that commit.**

   ```sh
   git fetch origin
   git tag -a vX.Y.Z -m "KeepDAG X.Y.Z" <sha of that main commit>
   ```

4. **Push the tag.**

   ```sh
   git push origin vX.Y.Z
   ```

5. **The workflow makes the release.** `release.yml` runs on the tag push: it checks that `VERSION`
   equals the tag without its `v` (and fails, making nothing, when it does not), takes the
   `## [X.Y.Z]` section of `CHANGELOG.md` as the release notes (and fails when there is none), and
   runs `gh release create vX.Y.Z` with them. Check the release page afterwards.

## When something goes wrong

- **The workflow failed on a version mismatch or a missing changelog section**: delete the tag
  (`git push origin :refs/tags/vX.Y.Z` and `git tag -d vX.Y.Z`), fix `VERSION` / `CHANGELOG.md`
  on `main` through the normal path, wait for CI, and tag again.
- **A release is wrong after it was published**: do not move or reuse the tag. Fix it on `main`
  and release the next patch version.
