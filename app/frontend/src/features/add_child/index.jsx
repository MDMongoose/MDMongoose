import AddChildDialog, { typeDefsKey } from './AddChildDialog.jsx'
import { addChildApi } from './api.js'
import { api } from '../../core/api.js'

// Add Child: a child node with the union form of its types, or a new NodeType.
export default {
  name: 'add_child',
  actions: ['add_child'],
  // light: the property definitions of the first allowed child type
  preload: (node) => {
    const t = (node.allowed_child_types || [])[0]?.uid
    return t ? { key: typeDefsKey(t), fetch: () => api.node(t).then((n) => n.definition?.property_defs || []) } : null
  },
  render: ({ node, ctx, initial, reopen }) => <AddChildDialog node={node} meta={ctx.meta} onClose={ctx.close} initial={initial}
    onSave={(kind, body, state) => {
      const at = window.location.hash
      ctx.background(kind === 'node' ? {
        run: () => addChildApi.addChild(node.uid, body.name, body.types, body.values, body.user_defined),
        pending: `Adding ${body.name || 'the child'}…`,
        ok: (r) => { if (window.location.hash === at && r.uid) ctx.go(r.uid); return `Added ${body.name || 'the child'} under ${node.name}` },
        reopen: () => reopen(state),
      } : {
        run: () => addChildApi.createNodeType(body),
        pending: `Creating NodeType ${body.name}…`,
        ok: (r) => `NodeType ${body.name} created (${r.uid}) — add it to a node's Types to use it`,
        reopen: () => reopen(state), refreshOpts: { meta: true },
      })
    }} />,
}
