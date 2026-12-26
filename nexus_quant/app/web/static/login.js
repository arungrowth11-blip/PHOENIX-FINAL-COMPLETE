const form=document.getElementById("login-form");
const errorBox=document.getElementById("login-error");
form?.addEventListener("submit",async(event)=>{
  event.preventDefault();errorBox.textContent="";
  const data=new FormData(form);
  try{
    const response=await fetch("/auth/login",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({email:data.get("email"),password:data.get("password")})});
    const result=await response.json();
    if(!response.ok)throw new Error(result.detail||"Sign-in failed");
    window.location.replace("/");
  }catch(error){errorBox.textContent=error.message;}
});
