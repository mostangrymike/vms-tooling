$ SET DEFAULT SYS$SYSDEVICE:[MIKE.LYNX.LYNX292.SRC]
$ SET NOON
$ IF F$SEARCH("*.OBJ") .NES. "" THEN DELETE *.OBJ;*
$ IF F$SEARCH("LYNX.EXE") .NES. "" THEN DELETE LYNX.EXE;*
$ MODS = "DefaultStyle,GridText,HTAlert,HTFWriter,HTInit,HTML,LYBookmark,LYCgi,LYCharSets,LYCharUtils,LYClean,LYCookie,LYCurses,LYDownload,LYEdit,LYEditmap,LYForms,LYGetFile,LYHistory,LYJump,LYKeymap,LYLeaks,LYList,LYMail,LYMain,LYMainLoop,LYMap,LYNews,LYOptions,LYPrint,LYReadCFG,LYSearch,LYShowInfo,LYStrings,LYTraversal,LYUpload,LYUtils,LYexit,LYrcFile,TRSTable,LYmktime,UCAuto,UCAux,UCdomap,parsdate"
$ I = 0
$ LOOP:
$ M = F$ELEMENT(I,",",MODS)
$ IF M .EQS. "," THEN GOTO LINKIT
$ WRITE SYS$OUTPUT "--- compiling ",M
$ CC/PREFIX=ALL/NOMEMBER/DEFINE=(ACCESS_AUTH,LYNX_X86_64=1,UCX,__VMS_CURSES,USE_SSL,USE_OPENSSL_INCL)/NOLIST/OBJECT='M'/Include=([],[-],[.chrtrans],[-.WWW.Library.Implementation]) 'M'.c
$ I = I + 1
$ GOTO LOOP
$ LINKIT:
$ LINK /Executable = Lynx.exe DefaultStyle.obj, GridText.obj, HTAlert.obj, HTFWriter.obj, HTInit.obj, HTML.obj, LYBookmark.obj, LYCgi.obj, LYCharSets.obj, LYCharUtils.obj, LYClean.obj, LYCookie.obj, LYCurses.obj, LYDownload.obj, LYEdit.obj, LYEditmap.obj, LYForms.obj, LYGetFile.obj, LYHistory.obj, LYJump.obj, LYKeymap.obj, LYLeaks.obj, LYList.obj, LYMail.obj, LYMain.obj, LYMainLoop.obj, LYMap.obj, LYNews.obj, LYOptions.obj, LYPrint.obj, LYReadCFG.obj, LYSearch.obj, LYShowInfo.obj, LYStrings.obj, LYTraversal.obj, LYUpload.obj, LYUtils.obj, LYexit.obj, LYrcFile.obj, TRSTable.obj, LYmktime.obj, UCAuto.obj, UCAux.obj, UCdomap.obj, parsdate.obj, [-.WWW.Library.Implementation]WWWLib.olb/lib, sys$disk:[]UCXSHR.opt/opt,sys$disk:[]sslshr.opt/opt
$ WRITE SYS$OUTPUT "=== src build done ==="
$ DIR LYNX.EXE
