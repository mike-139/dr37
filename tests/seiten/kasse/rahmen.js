document.addEventListener("DOMContentLoaded", () => {
  document.querySelector("button").addEventListener("click", () => {
    window.top.opener.location = "kasse.html";
    window.top.close();
  });
});
