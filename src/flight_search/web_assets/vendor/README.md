# Vendored browser libraries

The browser app needs no build, so its libraries are served as unchanged files from this
directory. Prettier, ESLint and Stylelint skip it.

## Vue

| | |
|---|---|
| File | `vue.esm-browser.prod.js`, unchanged |
| Version | 3.5.46, released 2026-11-20 |
| Source | <https://registry.npmjs.org/vue/-/vue-3.5.46.tgz>, file `package/dist/vue.esm-browser.prod.js` |
| Tarball integrity | `sha512-0kW5CgfjMPBqmH158049SaE1muufp+K/ZyrwvSEwrwYky6QB7zL2y8kXfruneKb9O12eh0xAJL6CVSpzb9o0Kg==` |
| File SHA-256 | `7d04b1dad6e46eef25e99a4e606fd883f3bb09cd78857b52d1b0102a703a189d` |
| Vendored | 2026-11-28 |
| License | MIT, see `LICENSE` (copied from `package/LICENSE`) |

The ESM browser build contains the template compiler, so components can carry their template as
a string.

### Update

1. Read the integrity of the new version:
   `curl -s https://registry.npmjs.org/vue/<version> | jq -r .dist.integrity`.
2. Download `https://registry.npmjs.org/vue/-/vue-<version>.tgz` and check it against that value:
   `echo "sha512-$(openssl dgst -sha512 -binary vue-<version>.tgz | base64)"`.
3. Unpack it and replace `vue.esm-browser.prod.js` with `package/dist/vue.esm-browser.prod.js`
   and `LICENSE` with `package/LICENSE`.
4. Update version, release date, integrity, `shasum -a 256 vue.esm-browser.prod.js` and the
   vendored date in this README.
