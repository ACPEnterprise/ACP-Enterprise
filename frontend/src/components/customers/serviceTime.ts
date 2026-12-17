// The server has converted this instant using the recorded job time zone.
// Keep its calendar date and offset even when the browser is in another zone.
export function serviceTime(value: string) {
  return value.replace(/^(\d{4}-\d\d-\d\d)T/, "$1 ").replace(/Z$/, " UTC")
    .replace(/([+-]\d\d:\d\d)$/, " UTC$1");
}
