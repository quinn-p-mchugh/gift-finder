# Vendored libraries

`report.html` must work offline as one file, so these libraries are copied
here and built into the page when it is written. They are not loaded from a
CDN. `tests/test_style.py` checks that each file still matches the checksum
below, so an edit by hand is caught.

| File | Package | Version | License | SHA-256 |
|---|---|---|---|---|
| `itemsjs.umd.js` | [itemsjs](https://github.com/itemsapi/itemsjs) (`dist/index.umd.js`, source-map line removed) | 2.4.4 | Apache-2.0 (`LICENSE-itemsjs`) | `bb892d5b091f607aa57f74e84333642b8d6137036709a58686179eff206f969c` |
| `floating-ui.core.umd.min.js` | [@floating-ui/core](https://floating-ui.com/) (`dist/floating-ui.core.umd.min.js`) | 1.8.0 | MIT (`LICENSE-floating-ui`) | `65940d866a6b6d831394a4bbed99ed0a39330bac98b643386d9a2f87a1a1d5da` |
| `floating-ui.dom.umd.min.js` | [@floating-ui/dom](https://floating-ui.com/) (`dist/floating-ui.dom.umd.min.js`) | 1.8.0 | MIT (`LICENSE-floating-ui`) | `61a46f943c4e99379eaf073447811aec7e8b8f120d2f646316e01b7694bc90a3` |

## Upgrading

```bash
npm pack itemsjs@VERSION @floating-ui/core@VERSION @floating-ui/dom@VERSION
```

Unpack each `.tgz`, copy the files named above, remove the `sourceMappingURL`
line from `itemsjs.umd.js`, update the table (`sha256sum *.js`), and run the
tests: `tests/test_integration.py` drives the page in Chromium.
