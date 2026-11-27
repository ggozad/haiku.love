FROM node:26-slim
RUN npm install -g pnpm@12.21.0
WORKDIR /app/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend ./
RUN pnpm run build
EXPOSE 3000
CMD ["pnpm", "start"]
