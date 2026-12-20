import type { JsonSchemaObject, ScalarParamValue } from '@/types/api'

export function getSchemaDefaults(
  schema: JsonSchemaObject,
  existing?: Record<string, ScalarParamValue>,
): Record<string, ScalarParamValue> {
  const result: Record<string, ScalarParamValue> = {}
  const props = schema.properties ?? {}
  for (const [key, prop] of Object.entries(props)) {
    if (existing && existing[key] !== undefined) {
      result[key] = existing[key]
    } else if (prop.default !== undefined) {
      result[key] = prop.default
    } else if (prop.type === 'boolean') {
      result[key] = false
    } else if (prop.type === 'integer' || prop.type === 'number') {
      result[key] = prop.minimum ?? 0
    } else if (prop.enum && prop.enum.length > 0) {
      result[key] = prop.enum[0]
    } else {
      result[key] = ''
    }
  }
  return result
}

export function validateSchemaParams(
  schema: JsonSchemaObject,
  values: Record<string, ScalarParamValue>,
): Record<string, string> {
  const errors: Record<string, string> = {}
  const props = schema.properties ?? {}
  const required = new Set(schema.required ?? [])

  for (const [key, prop] of Object.entries(props)) {
    const val = values[key]
    const label = prop.title ?? key

    if (required.has(key) && (val === undefined || val === null || val === '')) {
      errors[key] = `${label} 为必填项`
      continue
    }

    if (val === undefined || val === '') continue

    if (prop.type === 'string') {
      const str = String(val)
      if (prop.minLength !== undefined && str.length < prop.minLength) {
        errors[key] = `${label} 长度不能少于 ${prop.minLength} 个字符`
      } else if (prop.maxLength !== undefined && str.length > prop.maxLength) {
        errors[key] = `${label} 长度不能超过 ${prop.maxLength} 个字符`
      } else if (prop.pattern) {
        try {
          const re = new RegExp(prop.pattern)
          if (!re.test(str)) {
            errors[key] = `${label} 格式不符合要求 (${prop.pattern})`
          }
        } catch {
          // ignore invalid regex
        }
      }
    }

    if (prop.type === 'integer' || prop.type === 'number') {
      const num = Number(val)
      if (Number.isNaN(num)) {
        errors[key] = `${label} 必须是数字`
      } else if (prop.type === 'integer' && !Number.isInteger(num)) {
        errors[key] = `${label} 必须是整数`
      } else if (prop.minimum !== undefined && num < prop.minimum) {
        errors[key] = `${label} 不能小于 ${prop.minimum}`
      } else if (prop.maximum !== undefined && num > prop.maximum) {
        errors[key] = `${label} 不能大于 ${prop.maximum}`
      }
    }

    if (prop.enum && prop.enum.length > 0 && !prop.enum.includes(val)) {
      errors[key] = `${label} 必须是允许的选项之一`
    }
  }

  return errors
}

export function pickAllowedSchemaParams(
  schema: JsonSchemaObject,
  values: Record<string, ScalarParamValue>,
): Record<string, ScalarParamValue> {
  const allowed: Record<string, ScalarParamValue> = {}
  const props = schema.properties ?? {}
  for (const [key, prop] of Object.entries(props)) {
    const raw = values[key]
    if (raw === undefined) continue
    if (prop.type === 'boolean') {
      allowed[key] = Boolean(raw)
    } else if (prop.type === 'integer') {
      allowed[key] = Math.trunc(Number(raw))
    } else if (prop.type === 'number') {
      allowed[key] = Number(raw)
    } else {
      allowed[key] = String(raw)
    }
  }
  return allowed
}
