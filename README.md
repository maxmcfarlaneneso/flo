# Dill Flowers expanded storefront

## Start
`pip install -r requirements.txt` then `python app.py`. Keep your existing `data/site.db` if deploying over the previous simple shop. Existing rows are migrated with extra delivery fields.

## Config
Set `DILL_SECRET_KEY` and `DILL_ADMIN_KEY` privately. Optional delivery price settings (pence): `DILL_LOCAL_DELIVERY_PENCE=400`, `DILL_EXTENDED_DELIVERY_PENCE=800`, `DILL_AM_DELIVERY_PENCE=500`. These are **illustrative defaults**, not verified prices.

## Shopify preparation
For real Shopify checkout, set `SHOPIFY_STORE_DOMAIN` (e.g. `example.myshopify.com`) and `SHOPIFY_STOREFRONT_TOKEN`, plus a product variant ID for **every** active product in the basket: `SHOPIFY_VARIANT_TIER_1`, `SHOPIFY_VARIANT_TIER_2`, `SHOPIFY_VARIANT_TIER_3`, `SHOPIFY_VARIANT_VOUCHER_25`, `SHOPIFY_VARIANT_VOUCHER_50`. The app uses Storefront API `cartCreate` with line attributes for florist's choice, preferences, voucher method and cart attributes for requested delivery. Shopify is responsible for collecting payment. Without full configuration, orders are saved as **unpaid requests**, never represented as paid. Configure matching Shopify delivery rates and eligibility: the site's delivery estimate is not itself charged by Shopify. Verify Shopify gift-card/eVoucher setup separately; a normal voucher product is not automatically a Shopify gift card.

## Delivery
Tuesday–Saturday; orders accepted Sunday/Monday for later days. Same-day requests only before 12 local server time. **Postcode eligibility is not implemented**: the button is a placeholder and zone selection is provisional. The owner must confirm coverage. No email notification is sent automatically.

## Galleries
Place files under `static/imgs/wedding-events/nola/*.png`, `static/imgs/wedding-events/another-event/*.jpg` etc. Each subfolder becomes a separate gallery section. The folder `nola` is a sample empty placeholder.

## Important
`data/site.db` and all uploaded image files should be backed up and stored on persistent disk. Keep `static/imgs/logo.png` and `static/imgs/insta.png` from your existing site. Replace Instagram `href="#"` with your actual URL in `templates/base.html`. The testimonial copy is intentionally placeholder text.

## Deployment caution
Back up the database before first run. The app automatically migrates legacy bouquet slugs to tier-1/tier-2/tier-3 while retaining IDs and photos. Do not enable Shopify checkout until the variants, checkout custom attributes, shipping zones and voucher products have been checked in a test store. The checkout handoff is prepared, not live-verified.
