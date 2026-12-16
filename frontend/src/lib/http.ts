import axios from 'axios'

/** Keep HTTP transport configuration independent of React and endpoint payloads. */
export function createApi(timeout: number, baseURL = '/api') {
  return axios.create({ baseURL, timeout })
}
