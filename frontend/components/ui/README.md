# Maia components

Button, Input and Label are adopted from the official shadcn **base-maia** registry on 2026-11-30, under the adjacent MIT notice:

- https://ui.shadcn.com/r/styles/base-maia/button.json
- https://ui.shadcn.com/r/styles/base-maia/input.json
- https://ui.shadcn.com/r/styles/base-maia/label.json

Local adaptations: client boundaries; 48px minimum button/icon targets (56px large); 54px, 16px inputs; consistent 15px semibold action text; a control-border token for outline buttons. The Base UI primitives and Maia variants remain in use. Customer semantic colors live in `app/customer.css`; structural dividers are intentionally distinct from control boundaries.

No CLI, animation package or icon package is required by these three components. Existing product icons are reused.
