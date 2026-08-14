document.querySelectorAll("pre.command").forEach(function(pre){
  var button=document.createElement("button");
  button.className="copy"; button.textContent="Copy";
  button.addEventListener("click",function(){navigator.clipboard.writeText(pre.innerText.replace(/Copy$/," ").trim());button.textContent="Copied";setTimeout(function(){button.textContent="Copy"},1200)});
  pre.appendChild(button);
});
