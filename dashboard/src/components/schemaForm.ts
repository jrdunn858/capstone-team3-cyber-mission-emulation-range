// What a SchemaField (task 5.5.2) needs from the form it's in. ScenarioFormView provides it, from the
// scenario form store, so the fields don't depend on the store and the steps placeholder's rule stays
// with the page.

import type { Component, InjectionKey } from 'vue'

import type { SchemaNode } from '@/api/types'

export interface SchemaForm {
  /** The problems to show under a field, by its path (see utils/scenarioFormat.ts). */
  messagesFor(field: string): string[]
  /** The operator has been in a field and left it, so its problems are shown from now on. */
  visit(field: string): void
  /** A field's value has changed. */
  edited(field: string): void
  /** An item or a setting has been added or removed. */
  reshaped(): void
  /** What to show after a group's fields, such as each test case's steps placeholder, or null. */
  after(path: string, part: SchemaNode): Component | null
}

export const SCHEMA_FORM: InjectionKey<SchemaForm> = Symbol('schema form')

/** The id of a field's input (or a group's frame), from its path, e.g. "field-test_cases-0-action". */
export function fieldId(path: string): string {
  return `field-${path.replace(/[^A-Za-z0-9_-]+/g, '-').replace(/-+$/, '') || 'scenario'}`
}
