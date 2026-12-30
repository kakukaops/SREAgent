"use strict";

async function request(action, data = {}) {
    const headers = {"Content-Type": "application/json"};
    const response = await fetch(`api/${action}`, {
        method: "POST",
        headers,
        body: JSON.stringify(data),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    return result;
}
