# Vendored SQLCipher Python binding

This directory contains the complete source from the `sqlcipher3` 0.7.0 source
distribution published on PyPI on 2026-12-20:

- source: `https://files.pythonhosted.org/packages/40/cf/5ea192a45c79e93a1a05fed799e502ceb1bd728479d3dfeb7bd5cc7a661c/sqlcipher3-0.7.0.tar.gz`;
- SHA-256: `715dca2516237cd0511b0ba1e14ec2091cb32bf7f0b5988b04115b4f908d4b66`;
- embedded SQLCipher: 4.22.0 Community Edition;
- embedded SQLite: 3.55.0.

The upstream source is redistributed under the Zlib text in `LICENSE`. The
embedded SQLCipher and SQLite notices are generated into the release license
inventory from their upstream source locations. `vendor/sqlite3.c` is what
SQLCipher's own v4.22.0 tag generates with `./configure --enable-update-limit`.

## Syncbox modifications

The altered source is plainly identified by this file and the local version
suffix `+syncbox.commoncrypto.1`. Syncbox makes only these build changes:

1. the distribution name is `sqlcipher3-wheels` so it satisfies
   pyrekordbox's existing dependency while continuing to expose the upstream
   `sqlcipher3` module;
2. OpenSSL and Conan build dependencies are removed;
3. `SQLCIPHER_CRYPTO_CC=1` selects SQLCipher's included CommonCrypto provider;
4. the extension links only Apple Security and CoreFoundation frameworks;
5. the macOS deployment target is fixed at 14.0;
6. debug paths/local symbols are omitted and Apple's reproducible linker mode
   is enabled so independent absolute build roots produce identical Mach-O
   bytes;
7. the package is marked private to prevent accidental publication.

No embedded SQLCipher, SQLite, or Python binding C source is modified.
