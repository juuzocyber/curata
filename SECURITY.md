# Security policy

## Supported versions

Curata is a single-owner beta. Security fixes target the latest beta release. Older versions do not receive backports. Keep Studio private and [back up your instance](deploy/README.md#upgrades-recovery-and-rollback) before upgrading.

## Report a vulnerability privately

On Curata’s GitHub repository, open **Security → Report a vulnerability**. Use [GitHub’s private reporting form](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability). If the form is missing, check that you are on the original project. Keep your report private until that channel is available.

Please include the affected version, deployment type, expected behavior, observed impact and a minimal example using disposable data. Omit feed links, server addresses, configuration IDs, credentials, browser cookies, backups, account details and viewing activity. Do not post sensitive reports, logs or screenshots in public issues.

## If a secret was exposed

Restrict access to the affected services, preserve protected recovery copies and rotate the exposed credentials at their issuer. Signing out leaves catalog links active. Follow the [private feed revocation procedure](deploy/README.md#revoking-a-compromised-catalog-link) for a compromised link. Isolate old backups before restoring them.
