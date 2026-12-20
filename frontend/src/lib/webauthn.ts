/**
 * WebAuthn helpers for base64url <-> ArrayBuffer conversion and credential JSON serialization.
 * Compatible with py_webauthn (backend/web_auth.py), Chrome, Safari (iOS 16+/18+), Firefox, and 1Password.
 */

export function isWebAuthnSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.PublicKeyCredential !== 'undefined' &&
    typeof navigator !== 'undefined' &&
    typeof navigator.credentials !== 'undefined' &&
    typeof navigator.credentials.get === 'function' &&
    typeof navigator.credentials.create === 'function'
  )
}

export function base64UrlToUint8Array(base64url: string): Uint8Array<ArrayBuffer> {
  const padding = '='.repeat((4 - (base64url.length % 4)) % 4)
  const base64 = (base64url + padding).replace(/-/g, '+').replace(/_/g, '/')
  const binary = atob(base64)
  const buffer = new ArrayBuffer(binary.length)
  const bytes = new Uint8Array(buffer)
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i)
  }
  return bytes
}

export function bufferToBase64Url(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer)
  let binary = ''
  for (let i = 0; i < bytes.byteLength; i += 1) {
    binary += String.fromCharCode(bytes[i])
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
}

interface RawDescriptor {
  id: string
  type: PublicKeyCredentialType
  transports?: AuthenticatorTransport[]
}

export function parseRequestOptionsFromJSON(
  raw: Record<string, unknown>,
): PublicKeyCredentialRequestOptions {
  const challenge = base64UrlToUint8Array(String(raw.challenge ?? ''))
  const allowRaw = Array.isArray(raw.allowCredentials)
    ? (raw.allowCredentials as RawDescriptor[])
    : undefined

  return {
    ...(raw as unknown as PublicKeyCredentialRequestOptions),
    challenge,
    allowCredentials: allowRaw?.map((c) => ({
      ...c,
      id: base64UrlToUint8Array(c.id),
    })),
  }
}

export function parseCreationOptionsFromJSON(
  raw: Record<string, unknown>,
): PublicKeyCredentialCreationOptions {
  const challenge = base64UrlToUint8Array(String(raw.challenge ?? ''))
  const rawUser = (raw.user ?? {}) as Record<string, unknown>
  const excludeRaw = Array.isArray(raw.excludeCredentials)
    ? (raw.excludeCredentials as RawDescriptor[])
    : undefined

  return {
    ...(raw as unknown as PublicKeyCredentialCreationOptions),
    challenge,
    user: {
      ...(rawUser as unknown as PublicKeyCredentialUserEntity),
      id: base64UrlToUint8Array(String(rawUser.id ?? '')),
    },
    excludeCredentials: excludeRaw?.map((c) => ({
      ...c,
      id: base64UrlToUint8Array(c.id),
    })),
  }
}

export function serializeAssertionCredential(
  cred: PublicKeyCredential,
): Record<string, unknown> {
  const res = cred.response as AuthenticatorAssertionResponse
  return {
    id: cred.id,
    rawId: bufferToBase64Url(cred.rawId),
    type: cred.type,
    authenticatorAttachment: cred.authenticatorAttachment ?? undefined,
    response: {
      clientDataJSON: bufferToBase64Url(res.clientDataJSON),
      authenticatorData: bufferToBase64Url(res.authenticatorData),
      signature: bufferToBase64Url(res.signature),
      userHandle: res.userHandle ? bufferToBase64Url(res.userHandle) : null,
    },
  }
}

export function serializeAttestationCredential(
  cred: PublicKeyCredential,
): Record<string, unknown> {
  const res = cred.response as AuthenticatorAttestationResponse
  const transports =
    typeof res.getTransports === 'function' ? res.getTransports() : undefined
  return {
    id: cred.id,
    rawId: bufferToBase64Url(cred.rawId),
    type: cred.type,
    authenticatorAttachment: cred.authenticatorAttachment ?? undefined,
    response: {
      clientDataJSON: bufferToBase64Url(res.clientDataJSON),
      attestationObject: bufferToBase64Url(res.attestationObject),
      ...(transports ? { transports } : {}),
    },
  }
}
