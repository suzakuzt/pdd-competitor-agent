// Apply matching request deadlines inside the pinned official daemon client.
// This changes no Chrome permission, browser profile or collection boundary.
export function configureDaemonTimeout(Client) {
 const original=Client.prototype.callTool;
 Client.prototype.callTool=function(request,options={}){
  const timeout=request?.name==='list_pages'?120000:45000;
  return original.call(this,request,{...options,timeout});
 };
}
