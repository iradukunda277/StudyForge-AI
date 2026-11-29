(() => {
  'use strict';
  const $=id=>document.getElementById(id),register=location.pathname==='/register';
  let csrf='',busy=false;
  function currentTheme(){return document.documentElement.dataset.theme||'light';}
  function renderTheme(){const dark=currentTheme()==='dark',button=$('authThemeToggle');if(!button)return;button.querySelector('i').className=`bi ${dark?'bi-sun':'bi-moon-stars'}`;button.setAttribute('aria-label',dark?'Use light theme':'Use dark theme');}
  $('authThemeToggle')?.addEventListener('click',()=>{const theme=currentTheme()==='dark'?'light':'dark';document.documentElement.dataset.theme=theme;document.documentElement.style.colorScheme=theme;localStorage.setItem('studyforge-theme',theme);renderTheme();});
  if(register){
    document.title='Create account · StudyForge AI';$('authHeading').textContent='Create your account';
    $('authDescription').textContent='A private home for your chats and study materials.';
    $('authSubmit').querySelector('span').textContent='Create account';$('password').autocomplete='new-password';$('password').minLength=12;
    $('passwordHelp').hidden=false;$('confirmField').hidden=false;$('confirmPassword').required=true;
    $('switchPrompt').textContent='Already have an account?';$('switchLink').textContent='Sign in';$('switchLink').href='/login';
  }
  function showError(message){$('authError').textContent=message;$('authError').focus();}
  async function session(){
    const response=await fetch('/api/auth/session',{credentials:'same-origin',cache:'no-store'});
    const body=await response.json();if(!response.ok)throw new Error(body.error?.message||'Cannot connect. Refresh and try again.');
    if(body.authenticated){location.replace('/');return;}
    csrf=body.csrf_token;$('authSubmit').disabled=false;$('authStatus').textContent='';$('email').focus();
  }
  $('showPassword').addEventListener('click',()=>{
    const show=$('password').type==='password';$('password').type=show?'text':'password';
    $('showPassword').textContent=show?'Hide':'Show';$('showPassword').setAttribute('aria-label',show?'Hide password':'Show password');
    $('showPassword').setAttribute('aria-pressed',String(show));
  });
  $('authForm').addEventListener('submit',async event=>{
    event.preventDefault();if(busy||!csrf)return;$('authError').textContent='';
    if(register&&$('password').value!==$('confirmPassword').value){showError('The passwords do not match. Enter the same password in both fields.');return;}
    busy=true;$('authSubmit').disabled=true;$('authSubmit').classList.add('loading');$('authStatus').textContent=register?'Creating your account…':'Signing in…';
    try{
      const response=await fetch(register?'/api/auth/register':'/api/auth/login',{
        method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-StudyForge-Request':'1','X-CSRF-Token':csrf},
        body:JSON.stringify({email:$('email').value.trim(),password:$('password').value})
      });
      const body=await response.json();
      if(!response.ok){if(body.error?.code==='csrf_failed')await session();throw new Error(body.error?.message||'Unable to sign in. Please try again.');}
      $('password').value='';$('confirmPassword').value='';sessionStorage.removeItem('sf-chat');location.replace('/');
    }catch(error){showError(error instanceof TypeError?'Cannot connect to StudyForge. Check that the app is running.':error.message);}
    finally{busy=false;$('authSubmit').disabled=false;$('authSubmit').classList.remove('loading');$('authStatus').textContent='';}
  });
  renderTheme();
  session().catch(error=>{showError(error.message||'Cannot connect. Refresh and try again.');$('authStatus').textContent='';});
})();
