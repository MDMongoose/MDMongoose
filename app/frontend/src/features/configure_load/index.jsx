import { RunDialog } from '../../components/Dialogs.jsx'
import ConfigureLoadDialog, { loadConfigKey } from './ConfigureLoadDialog.jsx'
import { configureLoadApi } from './api.js'

// Configure Load and Load Childs of a Table node.
export default {
  name: 'configure_load',
  actions: ['configure_load', 'load_children'],
  preload: (node, action) => (action?.ui === 'configure_load'
    ? { key: loadConfigKey(node.uid), fetch: () => configureLoadApi.loadConfig(node.uid) } : null),
  render: ({ node, action, ctx }) => action?.ui === 'load_children'
    ? <RunDialog node={node} action={action} onClose={(ran) => { ctx.close(); if (ran) ctx.refresh() }} />
    : <ConfigureLoadDialog node={node} actions={ctx.actions} onClose={ctx.close} onSaved={ctx.done} />,
}
