/* global Zotero, Services, IOUtils, PathUtils, Ci */
var EconomistVocab;

async function startup({id,rootURI}) {
  Services.scriptloader.loadSubScript(rootURI+"vocab.js",this);
  await EconomistVocab.start(id);
}
function shutdown() { EconomistVocab?.stop(); }
function install() {}
function uninstall() {}

