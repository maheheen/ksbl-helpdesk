// Runs before the page paints so the saved light/dark theme does not flash.
try{var t=localStorage.getItem("ksbl-theme");if(t)document.documentElement.dataset.theme=t;}catch(e){}
