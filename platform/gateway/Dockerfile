# Project Marsa gateway: Nginx with the platform config. TLS files, if any, are mounted at /etc/nginx/marsa/.
FROM nginx:1.28-alpine
RUN rm -f /etc/nginx/conf.d/default.conf && mkdir -p /etc/nginx/marsa /var/cache/nginx/marsa
COPY marsa.conf.template /etc/nginx/templates/marsa.conf.template
COPY keycloak-proxy.conf /etc/nginx/marsa/keycloak-proxy.conf
ENV LISTEN=8080 CACHE_DIR=/var/cache/nginx/marsa UPLOAD_LIMIT=25m ADMIN_ALLOW=127.0.0.1 \
    API_UPSTREAM=api:8000 APPSERVER_UPSTREAM=appserver:8000 PORTAL_UPSTREAM=portal:8080 KEYCLOAK_UPSTREAM=keycloak:8080
EXPOSE 8080
