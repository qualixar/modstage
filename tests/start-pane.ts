// The launcher as a person sees it. On the terminal the picked agent's form is in the main pane; on the desktop a pick
// opens it in the Start tab (modstage-start). Picks (`pick:*`) go to the main pane, everything else to where the form is.
export async function launcherView($: any, main: any, surface: string) {
  if (surface !== 'desktop') return main
  const start: any = await $.ui.mount({ plugin: 'modstage', surface, component: 'Pane', requestId: 'modstage-start', props: {} as any, viewport: { columns: 130, rows: 80 } })
  const where = (q: any) => (typeof q?.key === 'string' && q.key.startsWith('pick:')) ? main : start
  return {
    press: (q: any) => where(q).press(q),
    input: (q: any) => where(q).input(q),
    find: async (q: any) => (await where(q).find(q)) ?? (q?.key ? undefined : await main.find(q)),
    unmount: async () => { await start.unmount(); await main.unmount() },
  }
}
