/** Install a renderer-level test responder. AppDialogHost receives the resolved event and closes its visible modal. */
export async function autoRespondAppDialogs(page, { directory } = {}) {
  await page.evaluate((chosen) => {
    const bridge = window.devflowDesktop;
    window.__appDialogTestEvents = [];
    bridge.onAppDialog((request) => {
      window.__appDialogTestEvents.push(request);
      const result = request.kind === 'picker'
        ? { response: chosen ? 1 : 0, canceled: !chosen, ...(chosen ? { filePaths: [chosen] } : {}) }
        : { response: request.buttons?.length > 1 ? request.buttons.length - 1 : 0 };
      void bridge.respondAppDialog(request.id, result);
    });
  }, directory);
}
