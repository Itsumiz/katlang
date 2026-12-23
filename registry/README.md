# Kat package registry

`index.json` is the registry katpkg reads. Each entry:

```json
{
  "name": "http",
  "version": "0.1.0",
  "description": "HTTP/1.1 server + client: router, res.json, keep-alive, chunked, timeouts (single-threaded)",
  "entry": "http.kat",
  "source": "../packages/http",
  "git": null,
  "keywords": ["http", "server", "web", "network", "router", "client"]
}
```

- `source`: local directory relative to this index, an https tarball
  URL (`.tar.gz`/`.tgz`/`.zip`), or — in a hosted index — a relative
  tarball path resolved against the index URL.
- `git`: clone URL instead of source (lockfile records the commit).
- Multiple entries with the same name = multiple versions; katpkg
  picks the highest unless `katpkg add name@x.y.z` pins one.

Host this file anywhere static and set
`KAT_REGISTRY_URL=https://katlang.dev/registry/index.json`
(domain is a placeholder, TBD) — no server code needed.
Publishing today = add an entry here; a real publish flow
(`katpkg publish`, accounts, signing) is roadmap.
