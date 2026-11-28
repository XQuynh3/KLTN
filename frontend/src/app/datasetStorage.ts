import type { Dataset } from '../features/data/pages/DataPage'

function openDatabase(): Promise<IDBDatabase> {
 return new Promise((resolve, reject) => {
  const request = indexedDB.open('retail-analytics', 1)
  request.onupgradeneeded = () => request.result.createObjectStore('datasets')
  request.onsuccess = () => resolve(request.result)
  request.onerror = () => reject(request.error)
 })
}

export async function loadDataset(): Promise<Dataset | null> {
 const database = await openDatabase()
 try {
  return await new Promise((resolve, reject) => {
   const request = database.transaction('datasets', 'readonly').objectStore('datasets').get('active')
   request.onsuccess = () => resolve(request.result ?? null)
   request.onerror = () => reject(request.error)
  })
 } finally { database.close() }
}

export async function saveDataset(dataset: Dataset): Promise<void> {
 const database = await openDatabase()
 try {
  await new Promise<void>((resolve, reject) => {
   const transaction = database.transaction('datasets', 'readwrite')
   transaction.objectStore('datasets').put(dataset, 'active')
   transaction.oncomplete = () => resolve()
   transaction.onerror = () => reject(transaction.error)
   transaction.onabort = () => reject(transaction.error ?? new Error('Dataset save aborted'))
  })
 } finally { database.close() }
}
