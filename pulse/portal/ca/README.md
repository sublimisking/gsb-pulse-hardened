# Bundled public intermediates

`gsb_intermediates.pem` holds two public CA certificates (no keys). They only help build the
chain when a portal node omits its intermediates. They are never trust anchors: the
chain must still end at a root from `certifi`.

| Subject | Issuer | Valid (UTC) | SHA-256 (DER) |
|---|---|---|---|
| CN=E-Tugra TLS RSA SubCA 2, O=SSL Corp, C=US | CN=E-Tugra TLS RSA CA 2, O=SSL Corporation, C=US | 2026-06-12 19:22:44 to 2036-06-09 16:51:22 | `f135ffb286fd1951b3c71a4c22d77aefeaaff7a4a035628288b9b9e693707f01` |
| CN=E-Tugra TLS RSA CA 2, O=SSL Corporation, C=US | CN=SSL.com TLS RSA Root CA 2022, O=SSL Corporation, C=US | 2026-06-12 16:51:23 to 2036-06-09 16:51:22 | `9574c647736e1af3ea347cfe7603b6456e91685e74c52ae590fc4c25ab767f99` |

Root in `certifi`: CN=SSL.com TLS RSA Root CA 2022, valid to 2046-08-19 16:34:21,
SHA-256 `8faf7d2e2cb4709bb8e0b33666bf75a5dd45b5de480f8ea8d4bfe6bebc17f2ed`.

Source: the Android tree of UruxUs/gsb-pulse (`android/app/src/main/res/raw/gsb_intermediates.pem`, in the git history).
Checked offline by `tests/portal/test_portal_tls.py`; the live portal chain was not checked.
