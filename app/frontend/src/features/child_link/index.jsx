import ChildLinkDialog, { LINK_TYPES_KEY } from './ChildLinkDialog.jsx'
import { childLinkApi } from './api.js'
import { api } from '../../core/api.js'

// Add Child Link: shows an existing node in a second place without copying it.
export default {
  name: 'child_link',
  actions: ['add_child_link'],
  preload: () => ({ key: LINK_TYPES_KEY, fetch: () => api.options('Enum(LinkTypes)') }),
  render: ({ node, ctx, initial, reopen }) => <ChildLinkDialog node={node} onClose={ctx.close} initial={initial}
    onSave={(target, lt, pos, ltName, state) => ctx.background({
      run: () => childLinkApi.link(node.uid, target.uid, lt, pos),
      pending: `Linking ${target.name}…`,
      ok: () => `${target.name} is linked under ${node.name}${ltName ? ` as ${ltName}` : ''}`,
      reopen: () => reopen(state),
    })} />,
}
