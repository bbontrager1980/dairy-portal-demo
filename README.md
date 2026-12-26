# Wholesale Order Management Portal

![Wholesale Order Management Portal](static/portfolio-preview.png)

An independently initiated, AI-assisted software implementation
addressing real operational challenges in commercial wholesale ordering.

**[Project Portfolio](https://dairy-portal-demo.fly.dev/)**
|
**[Interactive Demo](https://dairy-portal-demo.fly.dev/order/tok_demo_valley_market)**

## Business Context

This project originated from firsthand experience in commercial
delivery operations, where reliance on manual phone and text orders
created opportunities for missed submissions, order-entry errors,
and repetitive communication.

The application was developed to centralize customer ordering,
improve order visibility, and reduce manual administrative work.

The production version has been deployed in an active business
environment and serves 39 wholesale customer accounts.

The public repository contains a separate demonstration implementation
using synthetic data and simulated accounting integration.

## Production Implementation

As of December 20, 2026:

| Metric | Verified Result |
|---|---:|
| Configured Customer Accounts | 39 |
| Automated Unit Tests | 302 passed |
| Automated HTTP Integration Tests | 113 passed |
| Total Automated Tests | 415 passed |
| Live Customer Interface Checks | 39/39 passed |
| Failed Checks in Latest Validation | 0 |

The production implementation integrates directly with Manager.io
through REST APIs and supports controlled customer ordering,
invoice amendments, return processing, and accounting validation.

### Production Engineering and Reliability

- Accounting record discovery and customer identity verification.
- Date-specific invoice retrieval and amendment safeguards.
- Invoice revision fingerprints to detect conflicting changes.
- Role-aware handling of purchases and product returns.
- Transaction state tracking using a persistent SQLite journal.
- Server-side quantity, pricing, and submission validation.
- Controlled deployments with verified configuration backups.
- SHA-256 integrity verification before configuration activation.
- Post-deployment HTTP validation across all 39 customer accounts.

Production source code, customer records, credentials, and operational
configuration are not included in this public repository.

The production implementation and public demonstration are maintained
separately and do not currently have complete feature parity.

## Application Capabilities

| Feature | Functionality |
|---|---|
| Customer Ordering | Self-service product selection and quantity entry |
| Delivery Calendar | Cutoff-aware scheduling and existing order indicators |
| Business Rules | Server-side ordering deadline validation |
| Order Amendments | Modification of existing orders within permitted windows |
| Duplicate Protection | Safeguards against repeated order submissions |
| Return Tracking | Product returns and associated financial adjustments |
| Order History | Retrieval and restoration of existing order quantities |
| Financial Summaries | Itemized pricing, return credits, and net subtotals |
| Error Recovery | Preserves entered quantities when submissions are rejected |
| Responsive Design | Desktop and mobile layouts with light and dark themes |
| Keyboard Navigation | Quantity-field navigation and deliberate submission controls |
| Printable Confirmations | Itemized order confirmation suitable for printing |
| Visitor Isolation | Separate order histories for anonymous demo visitors |

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, Flask |
| Frontend | HTML, CSS, JavaScript |
| Integration | REST API |
| Application Server | Gunicorn |
| Packaging | Docker |
| Cloud Deployment | Fly.io |
| Version Control | Git, GitHub |

## Development Approach

I independently initiated and directed this project after identifying
recurring operational problems during commercial delivery work.

AI development tools assisted with planning, code generation,
troubleshooting, and implementation.

The application itself is not an AI-powered ordering system.

### My Contributions

- Identified operational inefficiencies and customer needs.
- Defined application requirements and business rules.
- Planned customer-facing workflows.
- Directed AI-assisted development and iterative refinement.
- Identified defects and evaluated corrective changes.
- Performed functional, regression, and cross-device testing.
- Managed application packaging and cloud deployment.
- Prepared a separate public demonstration environment.
- Maintained project documentation and version history.

## Testing and Validation

### Public Demo Validation

Development included iterative manual testing across desktop
and mobile devices.

| Test Area | Scenarios Evaluated |
|---|---|
| Order Submission | New orders and successful amendments |
| Duplicate Protection | Repeated submissions and correction workflows |
| Date Validation | Cutoff boundaries and eligible delivery dates |
| Order Retrieval | Date-specific retrieval and quantity restoration |
| Returns | Quantity matching and financial calculations |
| Error Recovery | Preservation of entered quantities |
| Visitor Isolation | Independent browser sessions and order histories |
| Responsive Layout | Desktop and mobile presentation |
| Keyboard Interaction | Tab, Enter, Next, and Done behavior |
| User Interface | Modal scrolling, dismissal, and theme consistency |

Testing focused on practical customer workflows, defect
identification, and verification of corrective changes.

These public demo checks were manual functional and regression
tests. The production implementation subsequently established a
separate automated validation suite.

### Production Automated Testing

| Test Category | Passed |
|---|---:|
| Unit Tests | 302 |
| HTTP Integration Tests | 113 |
| **Total** | **415** |

The production test suite covers business rules, accounting identity
validation, order discovery, quantity validation, return calculations,
amendment safeguards, transaction states, and failure handling.

Automated integration testing uses isolated Docker containers,
synthetic configuration, simulated accounting responses, and
restricted network access to prevent unintended live transactions.

The automated suite is maintained with the private production
implementation and is not currently included in this public repository.

### Controlled Live Validation

Production validation included:

- Successful creation of a designated test invoice.
- Retrieval and verification of persisted accounting records.
- Repeated amendments to the same invoice.
- Addition and subsequent removal of product returns.
- Verification of invoice quantities, prices, and financial totals.
- Removal of the designated test invoice after validation.
- Successful HTTP interface checks across all 39 customer accounts.

### Technical Troubleshooting Case Study

During controlled live testing, an invoice amendment was accepted
by the accounting system but rejected by the application's
post-write verification.

Investigation identified a numeric representation difference:
the submitted integer quantity was returned by the accounting
system as an equivalent floating-point value.

The revision fingerprint logic was corrected to normalize equivalent
numeric representations while preserving detection of meaningful
changes to accounting records.

A regression test was added, and subsequent live amendments,
return additions, and return removals completed successfully.

This process demonstrated defect investigation, root-cause analysis,
corrective implementation, regression testing, and controlled
production validation.

### Known Limitations

- The public demo does not yet include the complete production
  implementation or automated test suite.
- Production transaction tracking does not yet provide fully
  automated recovery and reconciliation.
- Automated product availability synchronization remains under
  development.
- Automated infrastructure health checks are not yet configured.
- Testing does not constitute a formal security audit.

## Public Demo

The public demonstration uses simulated customer accounts,
products, pricing, and order submissions.

- No real orders are placed.
- No live business credentials are used.
- No production customer records are accessed.
- Business system integration is simulated.
- Demo order histories are separated by browser session.
- Demo history may be lost during application redeployment.

### Suggested Demo Walkthrough

1. Open the interactive demo.
2. Select an eligible delivery date.
3. Enter product quantities.
4. Add product returns if desired.
5. Submit and confirm the simulated order.
6. Review the itemized confirmation.
7. Return to the order form.
8. Retrieve the existing order and load its quantities.
9. Modify quantities and submit an amendment.

## Repository Structure

    dairy-portal-demo/
    |-- app.py
    |-- config.json
    |-- demo_mock.py
    |-- templates/
    |   `-- portfolio.html
    |-- static/
    |   `-- portfolio-preview.png
    |-- Dockerfile
    |-- fly.toml
    |-- requirements.txt
    `-- README.md

## Project Objective

Demonstrate how independent initiative, operational experience,
structured problem-solving, and AI-assisted development can
transform an everyday business challenge into a functional
software solution.

---

**Brandon Bontrager**

Independent Project Portfolio

[View Project Portfolio](https://dairy-portal-demo.fly.dev/)

### Production Enhancement — December 20, 2026

Implemented and deployed additional workflow and reliability improvements based on real-world operational requirements.

- **Authoritative order indicators:** Calendar indicators reflect verified accounting records, including manually entered invoices and existing orders beyond their ordering cutoff.
- **Background synchronization:** Asynchronous accounting discovery, shared caching, automatic refresh, and cache invalidation minimize unnecessary API requests without blocking the customer interface.
- **Customer-specific data isolation:** Invoice ownership is verified before existing-order dates are exposed to customer interfaces.
- **Operational error prevention:** Persistent bottle and unit labels, reinforced quantity headings, and explicit crate-ordering warnings clarify ordering requirements.
- **Controlled deployment:** Validated container image deployed by immutable digest with a documented rollback checkpoint.

**Production validation results:**

- 356 unit tests passed.
- 113 HTTP integration tests passed.
- 17 automated Chrome behavior checks passed.
- 6 JavaScript syntax checks passed.
- 39 of 39 live customer interfaces successfully validated.
- 39 of 39 customer calendars independently reconciled against accounting records.
- Zero validation failures across these checks.

These results apply to the private production implementation. The public demonstration uses synthetic data and does not connect to the production accounting system.

## Production Security & Release Validation

**Latest production milestone: December 26, 2026**

The commercial implementation underwent a structured security
hardening, deployment, and acceptance testing cycle.

| Validation category | Result |
|---|---:|
| Live customer acceptance | 39/39 passed |
| Authorized driver customer access | 38/38 passed |
| Automated browser acceptance | 78/78 passed |
| PDF confirmation validation | 4/4 passed |
| Browser test failures | 0 |
| Skipped browser checks | 0 |

### Engineering & Operational Highlights

- Hardened authentication and authorization controls.
- Validated customer-specific access restrictions.
- Automated desktop and mobile browser regression testing using Playwright.
- Verified order submission and amendment workflows in an isolated test environment.
- Validated content security policies and HTTP security headers.
- Prepared and verified production backups and deployment rollback procedures.
- Completed accounting API credential rotation and revocation verification.
- Maintained release documentation and SHA-256 evidence integrity checks.

### Validation Scope

Production acceptance testing was read-only. Transactional browser
testing used synthetic data and isolated accounting integrations.
Live accounting write permissions were not independently exercised.

The public demonstration remains separate from the commercial
production environment and uses synthetic customer and accounting data.

Production credentials, customer information, internal configuration,
and raw security evidence are excluded from this documentation update.
