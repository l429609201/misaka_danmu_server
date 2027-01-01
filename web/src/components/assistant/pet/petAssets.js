import api from '@/apis/fetch'
import { petsUrl } from './useAppearance'

// 上传原始字节，避免将模型和纹理转成体积更大的 Base64 请求。
export async function importPet(file) {
  const { data } = await api.post(`${petsUrl}/import?filename=${encodeURIComponent(file.name)}`, file, {
    headers: { 'Content-Type': 'application/octet-stream' }, timeout: 90000,
  })
  return data
}

export async function loadPetAsset(pet, path, signal) {
  if (!pet.managed || !/^[a-f0-9]{24}$/.test(pet.key)) throw new Error('形象资源不可用')
  const { data } = await api.get(`${petsUrl}/${pet.key}/asset`, { path }, { signal, responseType: 'blob', timeout: 30000 })
  return data
}

export async function exportPet(key) {
  const { data } = await api.get(`${petsUrl}/${key}/export`, {}, { responseType: 'blob', timeout: 90000 })
  const link = document.createElement('a')
  link.download = `pet-${key}.zip`
  link.href = URL.createObjectURL(data)
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 30000)
}
