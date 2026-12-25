// The scheduler talks to the API with plain fetch. When authentication is on and the
// session has ended, any API call answers 401: send the planner to sign in again.
const nativeFetch = window.fetch.bind(window);
let leaving = false;

window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const response = await nativeFetch(input, init);
  const url = typeof input === 'string' ? input : input instanceof URL ? input.pathname : input.url;
  if (response.status === 401 && url.includes('/api/') && !url.includes('/api/floor/') && !leaving) {
    leaving = true;
    window.location.href = `/auth/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
  }
  return response;
};

export {};
