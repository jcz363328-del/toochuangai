"""Prepare the pinned Toonflow standalone build outside the portal source tree."""
import gzip
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import urllib.request

REVISION = '4c38a988cf15864603b322baa1cf23be2e4f1bad'
REPOSITORY = 'https://github.com/HBAI-Ltd/Toonflow-app.git'
BUN_VERSION = '1.4.5'
HOME = (Path(__file__).resolve().parents[2] / '_non_code_files' / 'toonflow'
        if os.name == 'nt' else Path('/opt/toonflow'))
APP = HOME / 'app'
SERVER = APP / 'build/server/index.js'
BUN = (HOME / 'runtime/node_modules/@oven/bun-windows-x64/bin/bun.exe'
       if os.name == 'nt' else Path('/usr/local/bin/bun'))


def git(*args):
    return subprocess.check_output(['git', *args], cwd=APP).decode('utf-8')


def checkout():
    APP.mkdir(parents=True, exist_ok=True)
    if not (APP / '.git').exists():
        if any(APP.iterdir()):
            raise RuntimeError(f'安装目录非空，请检查 {APP}')
        git('init', '-q')
        git('remote', 'add', 'origin', REPOSITORY)
    if git('remote', 'get-url', 'origin').strip() != REPOSITORY:
        raise RuntimeError('Toonflow 仓库地址不符')
    if not git('rev-list', '-1', '--all').strip():
        git('fetch', '--depth=1', 'origin', REVISION)
        git('checkout', '--detach', REVISION)
    if git('rev-parse', 'HEAD').strip() != REVISION:
        raise RuntimeError('Toonflow 版本不符，请先检查现有安装')


def remove_home_promotions():
    """Remove both carousel mounts and their shared loader in the pinned web client."""
    path = APP / 'apps/web/src/pages/home/index.vue'
    text = path.read_text(encoding='utf-8')
    if 'homeAdvertisementCarousel' not in text:
        return

    # The preview, request and ad click handler form one block before home navigation.
    start = text.index('async function loadAdvertisements()')
    end = text.index('function showSection(', start)
    text = text[:start] + text[end:]
    text = text.replace('onMounted(() => {\n  void loadAdvertisements();\n});\n\n', '')
    text = text.replace('onMounted, onUnmounted', 'onUnmounted')
    text = ''.join(line for line in text.splitlines(keepends=True) if not line.lstrip().startswith((
        '<homeAdvertisementCarousel ', 'import homeAdvertisementCarousel ',
        'import type { HomeAdvertisement,', 'import http from "@/lib/http";',
        'const advertisements = ', '.topPromotion ', '.sidebarPromotion ',
    )))
    # Sidebar, scroll area and asset library share the single remaining grid row.
    text = text.replace('grid-template-rows: auto minmax(0, 1fr);', 'grid-template-rows: minmax(0, 1fr);')
    text = text.replace('grid-row: 2;', 'grid-row: 1;')
    path.write_text(text, encoding='utf-8')


def adapt_source():
    remove_home_promotions()
    # Only prefix local client routes. Keep Express router paths, provider URLs
    # and server-internal requests intact. Plugin URL checks match the new URLs.
    files = git('grep', '-Ilz', '-e', '/api/', 'HEAD', '--', 'apps/web/src',
                'packages/nodeScaffold/src', 'packages/nodeShared/src', 'packages/nodes',
                'packages/pluginServer/src/localModelClient.ts', 'packages/ffmpeg/src/browser.ts',
                'packages/toolScaffold/src/client.ts', 'packages/tools/**/*.vue',
                'packages/multiTenant/*Web').strip('\0').split('\0')
    for name in files:
        path = APP / name.removeprefix('HEAD:')
        if path.suffix not in ('.vue', '.ts'):
            continue
        text = path.read_text(encoding='utf-8')
        updated = re.sub(r'(?<=["\x60\x27^])/api/', '/ai/toonflow/api/', text)
        if updated != text:
            path.write_text(updated, encoding='utf-8')

    def replace(relative, old, new):
        path = APP / relative
        text = path.read_text(encoding='utf-8')
        if new in text:
            return
        if text.count(old) != 1:
            raise RuntimeError(f'无法适配 {relative}')
        path.write_text(text.replace(old, new), encoding='utf-8')

    replace('apps/web/vite.config.ts', 'css: { postcss:', 'base: "/ai/toonflow/",\n  css: { postcss:')
    replace('apps/web/src/lib/http.ts', r'^\/api\/', r'^\/ai\/toonflow\/api\/')
    # Apply after prefixing the routes. A second setup must preserve the same picker.
    adapters = Path(__file__).resolve().parent / 'toonflow'
    picker = (adapters / 'workspacePicker.patch').read_text(encoding='utf-8').encode('utf-8')
    if subprocess.run(['git', 'apply', '--reverse', '--check'], cwd=APP, input=picker,
                      stderr=subprocess.DEVNULL).returncode:
        subprocess.run(['git', 'apply'], cwd=APP, input=picker, check=True)
    for route in ('nodes/get', 'tools/renderers', 'ext/list', 'workspaces/files/link'):
        replace(f'apps/server/src/routes/{route}.ts', 'url: `/api/', 'url: `/ai/toonflow/api/')

    # Accept only the portal proxy. Internal calls to the Express app are unaffected.
    replace('apps/server/src/index.ts', 'const server = app.listen(realPort,', '''
const portalKey = process.env.TOONFLOW_PROXY_KEY;
if (!portalKey) throw new Error("Missing Toonflow proxy credentials");
delete process.env.TOONFLOW_PROXY_KEY;
const { createServer } = await import("node:http");
const server = createServer((req, res) => {
  if (req.headers["x-portal-key"] !== portalKey) {
    res.writeHead(403).end();
    return;
  }
  delete req.headers["x-portal-key"];
  app(req, res);
}).listen(realPort, "127.0.0.1",''')
    replace('apps/server/src/utils/pluginServer/gateway.ts', 'hostname: "0.0.0.0"', 'hostname: "127.0.0.1"')

    # Register the portal at the server's model catalog and execution boundaries.
    # Never persist its credentials in the user-editable settings snapshot.
    utils = 'apps/server/src/utils/'
    shutil.copyfile(adapters / 'portalModels.ts', APP / utils / 'portalModels.ts')
    settings = 'apps/web/src/components/settings/'
    shutil.copyfile(adapters / 'portalProviderCard.vue', APP / settings / 'portalProviderCard.vue')
    for scope in ('language', 'media'):
        panel = settings + f'panels/{scope}Model/index.vue'
        replace(panel, '<div class="itemList">', f'<div class="itemList">\n      <portalProviderCard scope="{scope}" />')
        replace(panel, '<script setup lang="ts">', '''<script setup lang="ts">
import portalProviderCard from "../../portalProviderCard.vue";''')
    replace(utils + 'ai/provider.ts', 'export function getConfiguredProviders() {',
            '''import { portalTextProviders } from "@/utils/portalModels";
export function getConfiguredProviders() {''')
    replace(utils + 'ai/provider.ts', 'return [...(account ? [account] : []),',
            'return [...portalTextProviders(), ...(account ? [account] : []),')
    replace(utils + 'ai/index.ts', 'export async function getConfiguredModel(providerId: string, modelId: string) {',
            '''import { refreshPortalModels } from "@/utils/portalModels";
export async function getConfiguredModel(providerId: string, modelId: string) {
  if (providerId === "tuChuang" && !modelGateway.enabled()) await refreshPortalModels();''')
    replace(utils + 'ai/index.ts', 'return getConfiguredProviders().flatMap(item => {',
            'await refreshPortalModels();\n  return getConfiguredProviders().flatMap(item => {')
    replace(utils + 'ai/index.ts', 'maxRetries: configured.route ? 0 : 3,',
            'maxRetries: configured.route || configured.publicProviderId === "tuChuang" ? 0 : 3,')
    # A Toonflow agent normally retries the whole failed assistant turn after
    # 2/4/8 seconds. Let the portal retry only explicit upstream refusals.
    runtime = 'apps/server/src/agent/runtime/requests.ts'
    for path in (runtime, utils + 'ai/index.ts'):
        replace(path, 'import { createBillingUsageTracker }',
                'import { requestPortalText } from "@/utils/portalModels";\nimport { createBillingUsageTracker }')
    replace(utils + 'ai/index.ts', '      return files.fetch(input, init);', '''      const send = () => files.fetch(input, init);
      return !configured.execution && configured.publicProviderId === "tuChuang" && typeof init?.body === "string"
        ? requestPortalText(send, signal) : send();''')
    replace(runtime, '  if (configured?.route) session.setAutoRetryEnabled(false);',
            '''  const portalText = !configured?.execution && configured?.publicProviderId === "tuChuang";
  if (configured?.route || portalText) session.setAutoRetryEnabled(false);''')
    replace(runtime, '...(configured?.route ? { maxRetries: 0, maxTokens: configured.model.maxOutputTokens } : {}),',
            '...(configured?.route ? { maxRetries: 0, maxTokens: configured.model.maxOutputTokens } : portalText ? { maxRetries: 0 } : {}),')
    replace(runtime, '              const response = await request(input, { ...init, signal });',
            '''              const send = () => request(input, { ...init, signal });
              const response = portalText && typeof init?.body === "string"
                ? await requestPortalText(send, signal, onRetry) : await send();
              if (portalText && response.status === 429) {
                const detail = await response.clone().json().catch(() => null) as { error?: { message?: string } } | null;
                fatalError = { error: new Error(detail?.error?.message || "文本模型请求过多，请稍后再试。") };
              }''')

    # The scene editor requires a real worldRead before any layout operation.
    # Give the model that snapshot up front, as the stage editor already does.
    truman = 'packages/nodes/trumanMap/src/'
    replace(truman + 'holodeckAgent.ts', '    stageBrief: () => describeStage(',
            '''    sceneBrief: (signal: AbortSignal) => worldRead.execute({ section: "overview" }, signal),
    stageBrief: () => describeStage(''')
    replace(truman + 'index.vue', '${JSON.stringify(draft.stageBrief())}` : "";',
            r'''${JSON.stringify(draft.stageBrief())}`
      : `\n\n当前场景（本轮已执行 worldRead 读取 overview）：\n${JSON.stringify(await draft.sceneBrief(signal))}`;''')
    replace(truman + 'index.vue', '{ fast, briefAttached: lifeOnly }', '{ fast, briefAttached: true }')
    replace(truman + 'holodeckAgent.ts', '先 worldRead 读取当前接受态、真实 ID、选择范围和 capabilities。',
            '${options.briefAttached ? "当前场景已附 worldRead 的 overview 结果，可直接搭景。" : "先 worldRead 读取当前接受态、真实 ID、选择范围和 capabilities。"}')

    media = utils + 'media/generation.ts'
    replace(media, 'export async function listMediaModels(): Promise<MediaModel[]> {',
            '''import { portalMediaModels, portalMediaSource, portalMediaConfig } from "@/utils/portalModels";
export async function listMediaModels(): Promise<MediaModel[]> {''')
    replace(media, 'return installedProviders.filter(provider => provider.id !== "toonflow" || !!getAccountProvider())',
            'const personalModels = installedProviders.filter(provider => provider.id !== "tuChuang" && (provider.id !== "toonflow" || !!getAccountProvider()))')
    replace(media, '    } as MediaModel];\n  }));', '''    } as MediaModel];
  }));
  return [...await portalMediaModels(), ...personalModels];''')
    replace(media, '["toonflow", "apiMart", "metaso", "compshare"]',
            '["toonflow", "apiMart", "metaso", "compshare", "tuChuang"]')
    replace(media, '  const info = await getMediaProvider(request.providerId);', '''  if (request.providerId === "tuChuang") {
    const models = await portalMediaModels();
    if (!resume && !models.some(model => model.modelId === request.modelId && model.type === mediaType)) {
      invalid("图创模型不可用，请刷新模型列表");
    }
    const provider = await loadMediaProviderSource(portalMediaSource, portalMediaConfig(), signal, undefined, directory, saveTaskData);
    return { provider, request };
  }
  const info = await getMediaProvider(request.providerId);''')


def prepare_media():
    target = HOME / 'data/ffmpeg/win32-x64'
    target.mkdir(parents=True, exist_ok=True)
    # Checksums of the compressed Windows release from packages/ffmpeg/src/catalog.ts.
    for tool, digest in (
        ('ffmpeg', '8883a3dffbd0a16cf4ef95206ea05283f78908dbfb118f73c83f4951dcc06d77'),
        ('ffprobe', 'f309e6223ad89d2fe54bccd420a7709b66fd27540674e92309578ed491a43c8d'),
    ):
        output = target / (tool + '.exe')
        if output.exists():
            continue
        url = f'https://cdn.npmmirror.com/binaries/ffmpeg-static/b6.1.1/{tool}-win32-x64.gz'
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read(128 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f'{tool} 下载校验失败')
        output.write_bytes(gzip.decompress(data))


def initialize_data(directory):
    (directory / 'data/workspaces/myProject').mkdir(parents=True, exist_ok=True)
    key_path = directory / 'proxy.key'
    if not key_path.exists():
        with key_path.open('x', encoding='ascii') as key:
            key.write(secrets.token_hex(32))


def main():
    checkout()
    adapt_source()
    if os.name == 'nt' and not BUN.exists():
        subprocess.run([shutil.which('npm.cmd') or 'npm', 'install', '--prefix', str(HOME / 'runtime'),
                        '--no-audit', '--no-fund', '--ignore-scripts', '@oven/bun-windows-x64@' + BUN_VERSION],
                       check=True)
    os.environ['PATH'] = str(BUN.parent) + os.pathsep + os.environ['PATH']
    if subprocess.check_output([BUN, '--version'], text=True).strip() != BUN_VERSION:
        raise RuntimeError('Bun 版本不符合 Toonflow 锁定版本')
    # The Linux image supplies FFmpeg. Only create its secret at container startup.
    if os.name == 'nt':
        prepare_media()
        initialize_data(HOME)
    subprocess.run([BUN, 'install', '--frozen-lockfile'], cwd=APP, check=True)
    subprocess.run([BUN, 'run', 'build:server'], cwd=APP, check=True)


if __name__ == '__main__':
    main()
