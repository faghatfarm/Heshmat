/* Heshmat — the "Check This Page's Text" button in Reading. The window itself is page_text.html. */
(()=>{
const isPdfBook=()=>/\.?pdf$/i.test(activeBook.format||'')||/\.pdf$/i.test(activeBook.path||'');
$('checkPageText').addEventListener('click',async()=>{
  if(!activeBook){toast('Open a PDF book first.');return}
  if(!isPdfBook()){toast("Check This Page's Text is for PDF books.");return}
  try{
    const r=await callApi('page_text_open',currentPage);
    if(!r.ok)toast(r.error||'Could not open the text window.');
  }catch(e){toast(e.message)}
});
})();
