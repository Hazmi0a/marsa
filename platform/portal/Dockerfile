# Project Marsa portal front end: static files behind Nginx (03 Components). Built per client from the
# interface specification; runtime settings come from /config.json, written from env at start.
FROM node:22-alpine AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.28-alpine
RUN rm -f /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html
COPY nginx-portal.conf /etc/nginx/conf.d/portal.conf
COPY write-config.sh /docker-entrypoint.d/40-marsa-config.sh
ENV MARSA_OIDC_ISSUER=http://portal.localhost:8080/auth/realms/marsa MARSA_OIDC_PORTAL_CLIENT=marsa-portal MARSA_PRODUCT_NAME=Marsa
EXPOSE 8080
