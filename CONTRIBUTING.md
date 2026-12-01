# Contributing

Contributions are welcome, and they are greatly appreciated! Every little bit helps, and credit will always be given.

You can contribute in many ways:

## Types of Contributions

### Report Bugs

Report bugs at https://github.com/TheAntTeam/antcam/issues.

If you are reporting a bug, please include:

- Your operating system name and version.
- Any details about your local setup that might be helpful in troubleshooting.
- Detailed steps to reproduce the bug.

### Fix Bugs

Look through the GitHub issues for bugs. Anything tagged with "bug" and "help wanted" is open to whoever wants to implement it.

### Implement Features

Look through the GitHub issues for features. Anything tagged with "enhancement" and "help wanted" is open to whoever wants to implement it.

### Write Documentation

AntCAM could always use more documentation, whether as part of the official docs, in docstrings, or even on the web in blog posts, articles, and such.

Project documentation lives in `src/antcam_rc4/docs/` (Markdown).

### Submit Feedback

The best way to send feedback is to file an issue at https://github.com/TheAntTeam/antcam/issues.

If you are proposing a feature:

- Explain in detail how it would work.
- Keep the scope as narrow as possible, to make it easier to implement.
- Remember that this is a volunteer-driven project, and that contributions are welcome :)

## Get Started!

Ready to contribute? Here's how to set up AntCAM (RC4, in `src/antcam_rc4/`) for local development.
You need [uv](https://docs.astral.sh/uv/), Python 3.13 and a Rust toolchain >= 1.95 (the geometric
kernel is built from source).

1. Fork the `antcam` repo on GitHub.
2. Clone your fork locally:

   ```sh
   git clone git@github.com:your_name_here/antcam.git
   ```

3. Install your local copy with uv (this also builds the kernel binding):

   ```sh
   cd antcam/src/antcam_rc4
   uv sync
   ```

4. Create a branch for local development:

   ```sh
   git checkout -b name-of-your-bugfix-or-feature
   ```

   Now you can make your changes locally.

5. When you're done making changes, check that your changes pass formatting, linting, type checking
   and the tests (from `src/antcam_rc4`):

   ```sh
   uv run ruff format --check .
   uv run ruff check .
   uv run ty check
   QT_QPA_PLATFORM=offscreen uv run pytest
   ```

   If you changed the Rust kernel (`kernel/`), rebuild the binding and run its tests:

   ```sh
   uv sync --reinstall-package antcam-solidcraft
   cd kernel && cargo test --profile ci -p solidcraft-kernel -p solidcraft-geom
   ```

6. Commit your changes and push your branch to GitHub:

   ```sh
   git add .
   git commit -m "Your detailed description of your changes."
   git push origin name-of-your-bugfix-or-feature
   ```

7. Submit a pull request through the GitHub website.

## Pull Request Guidelines

Before you submit a pull request, check that it meets these guidelines:

1. The pull request should include tests.
2. If the pull request adds functionality, the docs in `src/antcam_rc4/docs/` should be updated.
3. The pull request should work on Python 3.13. Tests run in GitHub Actions on every pull request to
   the main branch.
4. Changes to the geometric kernel must be marked with `AntCAM:` comments and listed in
   `src/antcam_rc4/kernel/PROVENANCE.md`.
5. Code under `archive/` is legacy: do not change it.

## Tips

To run a subset of tests (from `src/antcam_rc4`):

```sh
uv run pytest tests/test_features.py -k hole
```

## Releasing

The release process for RC4 (wheels with the compiled kernel, changelog, tags) is not defined yet:
it is part of the packaging phase of the roadmap. The legacy PyPI flow of the old `antcam` package
is documented in `archive/root/`.

## Code of Conduct

Please note that this project is released with a [Contributor Code of Conduct](CODE_OF_CONDUCT.md). By participating in this project you agree to abide by its terms.
