/**
 * The admin app.
 * Two lines.
 */
export function start(): void {
  const url = "http://example.com"; // the url
  // eslint-disable-next-line no-console
  console.log(url); // eslint-disable-line no-console
}

/** Internal helper. */
function helper(): number {
  return 1; // @ts-ignore
}

/* block
   comment
   of four
   lines */
export const VALUE = helper();
