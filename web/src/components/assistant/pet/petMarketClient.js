// 只向同源认证接口发送市场和标识符，不把目录里的链接交给带令牌的请求客户端。
const root = '/api/ui/assistant/pet-market'
const pageSize = 8
export const petMarkets = [
  { value: 'codex-pets', label: 'Codex Pets', home: 'https://codex-pets.net/' },
  { value: 'openpets', label: 'OpenPets', home: 'https://openpets.dev/' },
  { value: 'petdex', label: 'Petdex', home: 'https://petdex.dev/' },
]

function provider(market) {
  const entry = petMarkets.find(option => option.value === market)
  if (!entry) throw new Error('market')
  return entry
}

function validId(id) {
  return typeof id === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(id)
}

/** 对市场返回的展示字段进行投影，来源链接只允许官方的形象详情页。 */
export async function searchMarket(api, market, keyword, page, signal) {
  const { home } = provider(market)
  const { data } = await api.get(`${root}/items`, { market, keyword: keyword.trim(), page, pageSize },
    { signal, timeout: 45000 })
  if (!Array.isArray(data?.items) || data.items.length > pageSize || typeof data.hasMore !== 'boolean') {
    throw new Error('catalog')
  }
  const prefix = home + (market === 'codex-pets' ? '#/pets/' : 'pets/')
  const text = value => typeof value === 'string' ? value.trim() : ''
  const ids = new Set()
  const items = data.items.map(item => {
    if (!validId(item?.id) || ids.has(item.id) || !text(item.name)) throw new Error('item')
    ids.add(item.id)
    const url = text(item.sourceUrl)
    return {
      id: item.id, name: text(item.name), author: text(item.author), preview: item.preview === true,
      license: text(item.license), description: text(item.description),
      source: url.startsWith(prefix) && validId(url.slice(prefix.length)) ? url : home,
    }
  })
  return { items, hasMore: data.hasMore }
}

/** Petdex 返回整张 Codex 图集，仅对符合标准格子比例的图片裁取待机首帧。 */
export function isMarketSheet(width, height) {
  return width > 0 && width % 8 === 0 && [9, 11].some(rows =>
    height % rows === 0 && width * rows * 208 === height * 8 * 192)
}

/** 二进制响应必须经过类型和大小检查，预览不接收脚本、SVG、HTML 或压缩包。 */
export async function marketFile(api, market, id, preview, signal) {
  provider(market)
  if (!validId(id)) throw new Error('id')
  const action = preview ? 'preview' : 'download'
  const { data } = await api.get(`${root}/${action}`, { market, id },
    { signal, timeout: 45000, responseType: 'blob' })
  if (!(data instanceof Blob) || !data.size || data.size > 8 * 1024 * 1024) throw new Error('size')
  const formats = preview
    ? new Map([['image/webp', 'webp'], ['image/png', 'png'], ['image/jpeg', 'jpg'], ['image/gif', 'gif']])
    : new Map([['image/webp', 'webp'], ['image/png', 'png'], ['application/zip', 'zip']])
  const ext = formats.get(data.type.split(';')[0])
  if (!ext) throw new Error('format')
  // Petdex 无 ZIP 时返回完整图集，显式标识以便导入器识别等比缩放版本。
  const stem = !preview && market === 'petdex' && ext !== 'zip' ? `${id}.spritesheet` : id
  return new File([data], `${stem}.${ext}`, { type: data.type })
}
