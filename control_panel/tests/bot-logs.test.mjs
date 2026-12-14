import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const source=readFileSync(new URL('../src/BotLogs.tsx',import.meta.url),'utf8');
const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;
const exports={};
vm.runInNewContext(compiled,{exports,require:()=>({})});
const {filterBotLog}=exports;
const line=(level,message)=>level.padEnd(10)+' - 2026-12-14 16:23:10,042 - bot : '+message;
test('filters exact formatted warnings and preserves traceback continuation',()=>{
 const rows=[line('INFO','contains ERROR but not a warning'),line('WARNING','membership sync'),line('ERROR','timeout'),'Traceback follows','  File abc',line('INFO','healthy')];
 assert.equal(filterBotLog(rows.join('\r\n'),true),rows.slice(1,5).join('\n'));
});
test('drops initial tail fragment; full mode preserves the remaining ordering',()=>{
 assert.equal(filterBotLog('lost prefix\n'+line('CRITICAL','bad'),false,true),line('CRITICAL','bad'));
 assert.equal(filterBotLog('unclassified prefix\n'+line('INFO','ok'),true,true),'');
});
