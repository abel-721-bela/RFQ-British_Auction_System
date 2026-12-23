const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000/api";

export async function api(path, userId, options = {}) {
  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(userId ? { "X-User-Id": String(userId) } : {}),
      ...options.headers,
    },
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(result.detail || "Request failed. Check that the backend is running.");
  }
  return result;
}
