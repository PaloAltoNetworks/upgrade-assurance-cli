# CHANGELOG

<!-- version list -->

## v1.5.5 (2026-12-22)

### Bug Fixes

- Demo maintenance windows, popup runs, window rename and a post-upgrade check that keeps its
  findings ([#22](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/22),
  [`96ac1fa`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/96ac1fa4f8c3607ce23bf4533a4f99adde7cdda6))


## v1.5.4 (2026-12-15)

### Bug Fixes

- A Readme tab in the web interface, and a notice when a newer release is available
  ([#21](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/21),
  [`0de03a1`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/0de03a18f1d08cbc8df9d85507a21ef26425b23d))

- Documentation update: workflow diagram
  ([#21](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/21),
  [`0de03a1`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/0de03a18f1d08cbc8df9d85507a21ef26425b23d))


## v1.5.3 (2026-12-14)

### Bug Fixes

- Clearer readiness list, a report for each device, and one standard name for every saved file
  ([#20](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/20),
  [`c25b01d`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/c25b01d9d65f089d7cdd942b850aab07d008e2a0))


## v1.5.2 (2026-12-04)

### Bug Fixes

- Date a capacity result by when its tech support file was made, not by the firewall's clock
  ([#19](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/19),
  [`538449b`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/538449b939d246094d63257d0c7492f6897975ad))


## v1.5.1 (2026-12-04)

### Bug Fixes

- Let a release that stopped half way be published by hand
  ([`fd17e3a`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/fd17e3a395deec0d9becbde75133fe33f4624f77))


## v1.5.0 (2026-12-04)

### Chores

- Upload the distribution artifacts only when a release was made
  ([`e16edd3`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/e16edd3a413c3009a4483120c83e7b22b9623296))

### Features

- Readiness check that HA preemption is disabled
  ([#18](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/18),
  [`41d2dfe`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/41d2dfe3204824d4a9d646e658609cdcf28fd579))


## v1.4.0 (2026-12-04)

### Bug Fixes

- Keep device logs in a logs folder and tidy the page text
  ([#17](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/17),
  [`63cb851`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/63cb85164a8974c3b062bfb0e17f7a3b5c3983f4))


## v1.3.0 (2026-12-04)

### Features

- Web interface, YAML inventory, capacity analysis, snapshots and maintenance windows
  ([#16](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/16),
  [`915e06e`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/915e06eff3c13b5599b3e49780a87ee352d65568))


## v1.2.0 (2026-06-23)

### Features

- Users can now export tech-support files
  ([#13](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/pull/13),
  [`7e0642e`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/7e0642ec91430652b99bad911cbced0ca9615c4c))


## v1.1.1 (2026-04-22)

### Bug Fixes

- Force release due to bad commit message
  ([`b7839e2`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/b7839e28a78af8f0370f143883b46a94acc7f3d2))

### Chores

- Readme improvements
  ([`c112c60`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/c112c6024367fb5acfe4a2b0cd563cc78729597f))


## v1.1.0 (2026-04-01)

### Bug Fixes

- Bug in report reading when using panorama proxy
  ([`dd514ea`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/dd514ea91701c3c8d3ba6dbb9cc3c5e63d96d1de))

- Snapshot report now clearly lists passed or failed results
  ([`ffc01aa`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/ffc01aa5cf2e3221dc9f5f8f06cb7800d830ea4c))

### Chores

- Fix linting
  ([`271ebcf`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/271ebcf6b41f5084cba2d0451024b3523448e13f))

- Refactor tests slightly
  ([`7b8482e`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/7b8482ebc6bc32a3ebb27e69bc3e87b5fa38d677))

- Update check_config with complete example
  ([`4934673`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/49346736e890e4474746fa7945c509a31148b8b0))

- Update coverage CI
  ([`28f6402`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/28f64028584e382f3f2d3be11cf747483c1c26b7))

### Features

- CLI Now supports basic capacity reporting #4
  ([`7a3f0f5`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/7a3f0f5cd774977c96cd0a8270a7108d3dd9d0af))


## v1.0.1 (2026-03-31)

### Bug Fixes

- Force release to pypi
  ([`9840ab0`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/9840ab076f136a8323d2b2777f4fac2318800763))

### Chores

- Add pypi release CD
  ([`33ef912`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/33ef912aa82403c932db185a98c18d2d35065141))

- Fix build command in poetry file
  ([`51426fd`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/51426fd61df754eb8a723518bf15fdacb9bb9a12))

- Fix build command in poetry file to use poetry and install it first
  ([`9463fac`](https://github.com/PaloAltoNetworks/upgrade-assurance-cli/commit/9463fac0a6d8ee4e048f31e0c09a2635ee322468))


## v1.0.0 (2026-03-30)

- Initial Release
