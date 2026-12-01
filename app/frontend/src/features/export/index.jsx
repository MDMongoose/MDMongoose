import ExportDialog, { exportDefaults, exportKey } from './ExportDialog.jsx'
import { exportApi } from './api.js'

// Download (Self action, ui "export"): a branch as CSV or Excel, with a live preview.
export default {
  name: 'export',
  actions: ['export'],
  preload: (node) => {
    const o = exportDefaults(node)
    return { key: exportKey(node.uid, o), fetch: () => exportApi.exportPreview(node.uid, o) }
  },
  render: ({ node, ctx }) => <ExportDialog node={node} onClose={ctx.close} />,
}
