const path = require('node:path');
if (!process.env.SPORTMATE_BACKEND_DIST || !process.env.SPORTMATE_RELEASE_DIR) {
  throw new Error('Set SPORTMATE_BACKEND_DIST and SPORTMATE_RELEASE_DIR');
}
module.exports = {
  appId: 'cn.sportmate.desktop',
  productName: 'XMU SportMate',
  directories: { output: path.resolve(process.env.SPORTMATE_RELEASE_DIR) },
  files: ['main.cjs', 'icon.ico', 'icon.png', 'trayTemplate.png', 'trayTemplate@2x.png', 'package.json'],
  extraResources: [
    { from: path.resolve(process.env.SPORTMATE_BACKEND_DIST), to: 'backend' },
    { from: '../LICENSE.upstream', to: 'licenses/LICENSE.upstream' },
    { from: '../LICENSE.ddddocr', to: 'licenses/LICENSE.ddddocr' },
  ],
  mac: {
    target: 'dmg',
    icon: 'icon.icns',
    category: 'public.app-category.sports',
    minimumSystemVersion: '13.0',
    identity: '-',
    hardenedRuntime: false,
    notarize: false,
    artifactName: 'XMU-SportMate-V1.2-macOS-${arch}.${ext}',
  },
  win: { target: 'nsis', icon: 'icon.ico', signAndEditExecutable: false },
  nsis: {
    oneClick: false, perMachine: false, allowToChangeInstallationDirectory: true,
    createDesktopShortcut: true, createStartMenuShortcut: true,
    artifactName: 'XMU-SportMate-V1.2-Windows-x64-Setup.${ext}',
  },
};
