const error = decodeURIComponent(location.hash.slice(1));
if (error) document.querySelector("p").textContent = `The server stopped: ${error}. Trying again in a few seconds.`;
