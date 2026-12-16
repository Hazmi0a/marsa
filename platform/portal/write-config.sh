#!/bin/sh
# Runtime settings for the portal (same image for every environment).
cat > /usr/share/nginx/html/config.json <<JSON
{"issuer": "${MARSA_OIDC_ISSUER}", "clientId": "${MARSA_OIDC_PORTAL_CLIENT}", "productName": "${MARSA_PRODUCT_NAME}"}
JSON
