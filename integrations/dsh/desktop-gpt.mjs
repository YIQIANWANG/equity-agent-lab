// Loaded only inside DSH. Use the installed SDK's credential format and service.
// Never forward the credential document, account records or fallback environment.
import { constants } from 'node:fs'
import { open } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'

const sdk = createRequire(process.argv[1])
const { CredentialProvider } = await import(pathToFileURL(sdk.resolve('@deepseek-ai/dsh-credentials')))
const { parseCredentialsDocument } = await import(pathToFileURL(sdk.resolve('@deepseek-ai/dsh-credentials-local')))
const refName = 'OPENAI_API_KEY'

export default class DesktopGPT extends CredentialProvider {
  constructor(ctx, config) {
    super(ctx)
    // Cordis proxies service calls. Native private fields cannot be read through a proxy.
    Object.defineProperty(this, 'filename', { value: config.path })
  }

  async resolve(ref) {
    if (ref !== refName) return undefined
    const file = await open(this.filename, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
    try {
      const st = await file.stat()
      if (!st.isFile() || st.uid !== process.getuid() || (st.mode & 0o077) || st.size > 4194304)
        throw new Error('Unsafe credential file')
      const doc = parseCredentialsDocument(await file.readFile('utf8'), this.filename)
      const value = doc.refs.get(refName)
      if (value) return { value, source: 'file' }
    } catch {
      throw new Error('DSH GPT credential unavailable')
    } finally {
      await file.close()
    }
  }

  async describe(ref) {
    const configured = Boolean(await this.resolve(ref))
    return { configured, writable: false, ...(configured ? { source: 'file' } : {}) }
  }
  async readRecord() { return undefined }
  async describeRecord() { return { configured: false, writable: false } }
  async listRecords() { return [] }
  async set() { throw new Error('Read-only GPT credential') }
  async unset() { throw new Error('Read-only GPT credential') }
  async modifyRecord() { throw new Error('Read-only GPT credential') }
  async deleteRecord() { throw new Error('Read-only GPT credential') }
}
