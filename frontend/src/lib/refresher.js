// Throttled refresh: `run` happens at most once per `interval` ms while requests keep coming, and always
// once after the last request. A debounce would wait for a pause that a fast replay (or a busy symbol)
// never gives, leaving the inspector on stale content until the stream stops.
// `request(0)` runs on the next tick and replaces a pending run; `cancel()` drops a pending run.
export function createRefresher(run, interval = 700) {
  let timer = null
  const fire = () => {
    timer = null
    run()
  }
  return {
    request(delay = interval) {
      if (timer != null && delay > 0) return // the pending run will read the newest state
      clearTimeout(timer)
      timer = setTimeout(fire, delay)
    },
    cancel() {
      clearTimeout(timer)
      timer = null
    },
  }
}
