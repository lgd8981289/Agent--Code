import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'node:path'

const apiPort = Number(process.env.PORT ?? 4300)
const webPort = Number(process.env.WEB_PORT ?? 5178)

export default defineConfig({
	root: resolve(__dirname),
	plugins: [vue()],
	server: {
		port: webPort,
		strictPort: true,
		proxy: {
			'/api': `http://127.0.0.1:${apiPort}`
		}
	},
	build: {
		outDir: resolve(__dirname, '../web-dist'),
		emptyOutDir: true
	}
})
