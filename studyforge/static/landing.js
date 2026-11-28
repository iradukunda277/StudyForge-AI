(() => {
  'use strict';
  const button=document.getElementById('landingThemeToggle');
  function current(){return document.documentElement.dataset.theme||'light';}
  function render(){const dark=current()==='dark';button.querySelector('i').className=`bi ${dark?'bi-sun':'bi-moon-stars'}`;button.setAttribute('aria-label',dark?'Use light theme':'Use dark theme');}
  button.addEventListener('click',()=>{const theme=current()==='dark'?'light':'dark';document.documentElement.dataset.theme=theme;document.documentElement.style.colorScheme=theme;localStorage.setItem('studyforge-theme',theme);render();});
  render();
})();
