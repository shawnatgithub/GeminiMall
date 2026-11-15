# syntax=docker/dockerfile:1
# 筹开空间数字化平台 · 反向代理 + 前端静态（PRD §10.1 三服务之 proxy）
# 构建上下文 = app/frontend：docker build -t choukai-proxy app/frontend
FROM node:24-alpine AS build
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /build/dist /usr/share/nginx/html
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
