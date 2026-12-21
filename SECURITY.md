# Player safety and removal

A destination is an independent website. Its operator can see the connection and change the site after review. Do not enter credentials or payment details, install software, or grant access to your device to travel.

Report a suspicious listing to the registry maintainer through a GitHub issue with the city ID and the time you saw it. Do not post private information, sign-in links or exploit details. For a confidential report use GitHub's private security reporting when enabled.

Maintainers should remove a suspect card from main immediately, rerun publication and confirm the city is absent from both published indexes. An author must submit a new review before relisting. Treat a domain change like a new publisher. Check previously approved domains after ownership changes. Scheduled checks cannot establish whether a site is safe or detect all scripts, conditional content, tracking, redirects and later changes. Never test a suspect page with a signed-in browser.

PR checks read untrusted files as Git objects using the base validator, reject non-public addresses and pin a verified DNS result during HTTPS checks. They do not execute the website or load page resources. Limit registry write access, require owner review, and do not mix city submissions with changes to validation or workflow files. The network check job has no write access. Only the publisher job can push the generated indexes. Never add a user-supplied workflow to a privileged event.
