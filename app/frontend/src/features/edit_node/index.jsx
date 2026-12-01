import EditNodeDialog from './EditNodeDialog.jsx'

// Edit: the selected node's properties in a dialog (like Add Child).
export default {
  name: 'edit_node',
  actions: ['edit'],
  render: ({ node, ctx }) => <EditNodeDialog node={node} meta={ctx.meta} isAdmin={ctx.isAdmin} onClose={ctx.close} onGo={(u) => { ctx.close(); ctx.go(u) }}
    onSaved={(msg) => ctx.done(msg, { meta: true })} />,
}
