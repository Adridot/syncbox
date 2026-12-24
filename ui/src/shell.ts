/* Bridge to the Tauri shell. Every call degrades gracefully in plain
   browser dev (pnpm dev without the shell): dynamic imports + fallbacks. */

/** Asked by hand, once the supervisor has used up its own restarts. */
export async function restartSidecar(): Promise<void> {
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    await invoke('restart_sidecar')
  } catch {
    /* browser dev: no shell to ask */
  }
}

/** Every web page opens through the opener plugin: in a webview, target=_blank
    does not reach the system browser. */
export async function openExternal(url: string): Promise<void> {
  try {
    const { openUrl } = await import('@tauri-apps/plugin-opener')
    await openUrl(url)
  } catch (error) {
    if (hasShell()) throw error
    window.open(url, '_blank', 'noopener') // browser dev fallback
  }
}

/** Spotify links prefer the installed desktop app: the `spotify:` scheme
    errors when no app handles it (or the scheme is denied), and we fall
    back to the web URL. Browser dev goes straight to the web URL — a
    scheme probe is not possible there. */
export async function openSpotify(appUri: string, webUrl: string): Promise<void> {
  if (hasShell()) {
    try {
      const { openUrl } = await import('@tauri-apps/plugin-opener')
      await openUrl(appUri)
      return
    } catch {
      /* Spotify app absent — the web URL below covers it */
    }
  }
  await openExternal(webUrl)
}

/** Show a file or a folder in the Finder; does nothing in browser dev. */
export async function revealInFolder(path: string): Promise<void> {
  try {
    const { revealItemInDir } = await import('@tauri-apps/plugin-opener')
    await revealItemInDir(path)
  } catch {
    /* browser dev: nothing sensible to open */
  }
}

/** The log of the engine, found without it: it says why it does not start. */
export async function revealLog(): Promise<void> {
  try {
    const { dataDir, join } = await import('@tauri-apps/api/path')
    await revealInFolder(await join(await dataDir(), 'Syncbox', 'logs', 'syncbox.log'))
  } catch {
    /* browser dev */
  }
}

/** Native file and folder pickers. null when cancelled, and in browser dev,
    where there is no dialog plugin. */
export async function pickFile(): Promise<string | null> {
  try {
    const { open } = await import('@tauri-apps/plugin-dialog')
    const picked = await open({ multiple: false, directory: false })
    return typeof picked === 'string' ? picked : null
  } catch {
    return null // browser dev: keyboard entry stays available
  }
}

export async function pickDirectory(): Promise<string | null> {
  try {
    const { open } = await import('@tauri-apps/plugin-dialog')
    const picked = await open({ multiple: false, directory: true })
    return typeof picked === 'string' ? picked : null
  } catch {
    return null
  }
}

/** Native save dialog. It asks by itself before replacing a file, so the
    engine may overwrite the path it returns. */
export async function pickSaveFile(defaultName: string): Promise<string | null> {
  try {
    const { save } = await import('@tauri-apps/plugin-dialog')
    const picked = await save({ defaultPath: defaultName })
    return typeof picked === 'string' ? picked : null
  } catch {
    return null
  }
}

/** True inside the Tauri shell: what needs it (file pickers) hides otherwise. */
export function hasShell(): boolean {
  return '__TAURI_INTERNALS__' in window
}

/** The shell emits `backend-down` with an actionable lifecycle reason. */
export function onBackendDown(handler: (reason: string) => void): void {
  import('@tauri-apps/api/event')
    .then(({ listen }) =>
      listen<string>('backend-down', (event) => handler(event.payload)),
    )
    .catch(() => {
      /* browser dev: NetworkError polling covers it */
    })
}
