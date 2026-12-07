const esbuild = require('esbuild');

async function main() {
    await esbuild.build({
        entryPoints: ['./src/extension.ts'],
        bundle: true,
        outfile: './out/extension.js',
        external: ['vscode'],
        format: 'cjs',
        platform: 'node',
        sourcemap: true,
        minify: false,
    });
    await esbuild.build({
        entryPoints: ['./src/webview/panel.ts'],
        bundle: true,
        outfile: './out/webview/panel.js',
        format: 'iife',
        platform: 'browser',
        target: 'es2022',
        minify: false,
    });
    console.log('Build completed successfully.');
}

main().catch((err) => {
    console.error(err);
    process.exit(1);
});
