# CHANGELOG

<!-- version list -->

## v0.3.5 (2026-12-22)

### Bug Fixes

- **idp**: Keep authlib below 1.10
  ([`2347168`](https://github.com/jupyter-naas/abi/commit/23471689692e2760c2d8b7a3eb9d1f6cdfb053c6))

### Chores

- **deps**: Bump @types/node and the npm minor and patch group in Nexus
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps**: Bump five GitHub Actions, pinned by commit
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps**: Bump structlog to 26.1.0 and redis to 8.1.0 in the Nexus API
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps**: Bump the ABI, IdP and Nexus base images
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps**: Lock the workspace packages at their released versions
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps-dev**: Bump mypy to 2.4.1 and pyrefly to 1.5.3
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))


## v0.3.4 (2026-12-04)

### Bug Fixes

- **idp**: A refresh the store fails mid-way leaves the refresh token usable
  ([#1789](https://github.com/jupyter-naas/abi/pull/1789),
  [`461446b`](https://github.com/jupyter-naas/abi/commit/461446b4e8a6e9ae878557567d4f3e5c59e557d7))


## v0.3.3 (2026-11-27)

### Bug Fixes

- **idp**: The engine readies the built-in IdP at boot, no step after start
  ([`00303fb`](https://github.com/jupyter-naas/abi/commit/00303fb04d54916e2d0c8bed9e9695d6feb38bf0))


## v0.3.2 (2026-11-27)

### Bug Fixes

- **idp**: Send sign-in codes from the deployment's own mailbox
  ([`a636703`](https://github.com/jupyter-naas/abi/commit/a63670301009bfdd7d50c5f9b34b0f1327660654))


## v0.3.1 (2026-11-23)

### Bug Fixes

- **idp**: Publish P-256 coordinates at their full width
  ([`ea99fa2`](https://github.com/jupyter-naas/abi/commit/ea99fa23cf3c586bf1ed07f91ef0eaa4c39fa843))

### Testing

- **idp**: Add PyJWT to the dev group
  ([`bcae9b5`](https://github.com/jupyter-naas/abi/commit/bcae9b5a562efa5aef9fadcee39a2db05e007e15))


## v0.3.0 (2026-11-18)

### Bug Fixes

- **idp**: Login pages follow the Nexus login design
  ([`fe07e2f`](https://github.com/jupyter-naas/abi/commit/fe07e2fff71cb8dff8019f50a18ef4e7548a336a))

### Code Style

- **idp**: Ruff format service.py
  ([`64a8109`](https://github.com/jupyter-naas/abi/commit/64a8109f4b5f9422d381b29597b30960ac198f08))

### Features

- **idp**: The code page links a local stack's mailbox
  ([`6863d08`](https://github.com/jupyter-naas/abi/commit/6863d084fd9252d4d52d77995e6a6bd665ab72e3))

- **idp**: The sign-in pages show the branding's favicon
  ([`d4e9c09`](https://github.com/jupyter-naas/abi/commit/d4e9c0932f3342d62961392945298f1ba55305f0))


## v0.2.0 (2026-11-17)

### Chores

- Maintenance across core, nexus, marketplace and deploy templates
  ([`232291c`](https://github.com/jupyter-naas/abi/commit/232291c110f3961bfeabc00fbcc3db6c1dc72537))

### Features

- **idp**: Mail the code to login_hint at once, so the address is typed once
  ([`11a41d2`](https://github.com/jupyter-naas/abi/commit/11a41d2a864cac600a9732f9c1b64c8c9e5d2385))


## v0.1.0 (2026-11-07)

- Initial Release
