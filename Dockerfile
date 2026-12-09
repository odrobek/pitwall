FROM node:24-slim
WORKDIR /app
COPY frontend/package*.json ./frontend/
RUN npm --prefix frontend ci
COPY package.json ./
COPY frontend ./frontend
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build && mkdir /data && chown -R node:node /data /app/frontend/.next
USER node
ENV PITWALL_DATA_DIR=/data
EXPOSE 8000
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s CMD node -e "fetch('http://localhost:8000/health').then(r=>{if(!r.ok)process.exitCode=1}).catch(()=>{process.exitCode=1})"
CMD ["npm", "run", "start"]
