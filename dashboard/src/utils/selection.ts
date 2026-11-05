// Dragging across text in a clickable table row, to select and copy it, ends with a click on that
// row. The pages check this first, so copying a name doesn't also open or select the row.

/** True when the operator has text selected on the page. */
export function isTextSelected(): boolean {
  return Boolean(window.getSelection()?.toString())
}
