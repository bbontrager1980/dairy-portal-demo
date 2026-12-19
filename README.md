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
environment and is used by wholesale customers.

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

These were manual functional and regression tests, not a
comprehensive automated test suite or formal security audit.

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
