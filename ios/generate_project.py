"""Generate the small dependency-free Xcode project deterministically."""
from pathlib import Path
import hashlib, plistlib
ROOT = Path(__file__).resolve().parent
PROJECT = ROOT/'Margin.xcodeproj'
PROJECT.mkdir(exist_ok=True)
def uid(value): return hashlib.sha256(value.encode()).hexdigest()[:24].upper()
def quote(value): return '"'+value.replace('\\','\\\\').replace('"','\\"')+'"'
objects = {}
def obj(key, contents): objects[uid(key)] = contents; return uid(key)
sources = sorted((ROOT/'Margin').glob('*.swift'))
refs=[];build=[]
for path in sources:
 ref=obj(str(path.name), f'isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = {quote("Margin/"+path.name)}; sourceTree = "<group>";');refs.append(ref)
 build.append(obj('build'+path.name,f'isa = PBXBuildFile; fileRef = {ref};'))
plist = {
 'CFBundleDisplayName':'Margin','CFBundleIdentifier':'$(PRODUCT_BUNDLE_IDENTIFIER)',
 'CFBundleName':'$(PRODUCT_NAME)','CFBundleExecutable':'$(EXECUTABLE_NAME)',
 'CFBundlePackageType':'APPL','CFBundleShortVersionString':'1.0','CFBundleVersion':'1',
 'UILaunchScreen':{},'UIBackgroundModes':['audio'],
 'UIApplicationSceneManifest':{'UIApplicationSupportsMultipleScenes':False},
 'UISupportedInterfaceOrientations':['UIInterfaceOrientationPortrait','UIInterfaceOrientationLandscapeLeft','UIInterfaceOrientationLandscapeRight'],
 'LSSupportsOpeningDocumentsInPlace':True,
 'CFBundleDocumentTypes':[{'CFBundleTypeName':'Books','LSItemContentTypes':['org.idpf.epub-container','com.adobe.pdf'],'LSHandlerRank':'Alternate'}],
 'NSAppTransportSecurity':{'NSAllowsLocalNetworking':True},
}
(ROOT/'Margin'/'Info.plist').write_bytes(plistlib.dumps(plist))
assetref=obj('assets', 'isa = PBXFileReference; lastKnownFileType = folder.assetcatalog; path = Margin/Assets.xcassets; sourceTree = "<group>";');refs.append(assetref)
assetbuild=obj('assetbuild', f'isa = PBXBuildFile; fileRef = {assetref};')
product=obj('product','isa = PBXFileReference; explicitFileType = wrapper.application; path = Margin.app; sourceTree = BUILT_PRODUCTS_DIR;')
products=obj('products',f'isa = PBXGroup; children = ({product},); name = Products; sourceTree = "<group>";')
main=obj('main',f'isa = PBXGroup; children = ({",".join(refs+[products])},); sourceTree = "<group>";')
sourcesphase=obj('sources','isa = PBXSourcesBuildPhase; buildActionMask = 2147483647; files = ('+','.join(build)+',); runOnlyForDeploymentPostprocessing = 0;')
frameworks=obj('frameworks','isa = PBXFrameworksBuildPhase; buildActionMask = 2147483647; files = (); runOnlyForDeploymentPostprocessing = 0;')
resources=obj('resources',f'isa = PBXResourcesBuildPhase; buildActionMask = 2147483647; files = ({assetbuild},); runOnlyForDeploymentPostprocessing = 0;')
configs=[];projectconfigs=[]
for name in ['Debug','Release']:
 settings={'ASSETCATALOG_COMPILER_APPICON_NAME':'AppIcon','PRODUCT_NAME':'Margin','PRODUCT_BUNDLE_IDENTIFIER':'app.margin.personalreader','INFOPLIST_FILE':'Margin/Info.plist','SWIFT_VERSION':'5.0','IPHONEOS_DEPLOYMENT_TARGET':'17.0','TARGETED_DEVICE_FAMILY':'1,2','CODE_SIGN_STYLE':'Automatic','DEVELOPMENT_TEAM':'','SDKROOT':'iphoneos','SUPPORTED_PLATFORMS':'iphoneos iphonesimulator','SUPPORTS_MACCATALYST':'NO','SWIFT_OPTIMIZATION_LEVEL':'-Onone' if name=='Debug' else '-O','DEBUG_INFORMATION_FORMAT':'dwarf' if name=='Debug' else 'dwarf-with-dsym','SWIFT_ACTIVE_COMPILATION_CONDITIONS':'DEBUG' if name=='Debug' else ''}
 configs.append(obj('config'+name,'isa = XCBuildConfiguration; name = '+name+'; buildSettings = {'+''.join(k+' = '+quote(v)+';' for k,v in settings.items())+'};'))
 projectconfigs.append(obj('projectconfig'+name,f'isa = XCBuildConfiguration; name = {name}; buildSettings = {{ CLANG_ENABLE_MODULES = YES; }};'))
configlist=obj('configlist','isa = XCConfigurationList; buildConfigurations = ('+','.join(configs)+',); defaultConfigurationIsVisible = 0; defaultConfigurationName = Release;')
projectlist=obj('projectlist','isa = XCConfigurationList; buildConfigurations = ('+','.join(projectconfigs)+',); defaultConfigurationIsVisible = 0; defaultConfigurationName = Release;')
target=obj('target',f'isa = PBXNativeTarget; buildConfigurationList = {configlist}; buildPhases = ({sourcesphase},{frameworks},{resources},); buildRules = (); dependencies = (); name = Margin; productName = Margin; productReference = {product}; productType = "com.apple.product-type.application";')
project=obj('project',f'isa = PBXProject; attributes = {{ LastUpgradeCheck = 2660; TargetAttributes = {{ {target} = {{CreatedOnToolsVersion = 26.6; }}; }}; }}; buildConfigurationList = {projectlist}; compatibilityVersion = "Xcode 14.0"; developmentRegion = en; hasScannedForEncodings = 0; knownRegions = (en, Base,); mainGroup = {main}; productRefGroup = {products}; projectDirPath = ""; projectRoot = ""; targets = ({target},);')
(PROJECT/'project.pbxproj').write_text('// !$*UTF8*$!\n{archiveVersion = 1; classes = {}; objectVersion = 56; objects = {\n'+ '\n'.join(k+' = { '+v+' };' for k,v in objects.items())+'\n}; rootObject = '+project+'; }\n')
shared=PROJECT/'xcshareddata'/'xcschemes';shared.mkdir(parents=True,exist_ok=True)
(shared/'Margin.xcscheme').write_text(f'''<?xml version="1.0" encoding="UTF-8"?>
<Scheme LastUpgradeVersion="2660" version="1.3"><BuildAction parallelizeBuildables="YES" buildImplicitDependencies="YES"><BuildActionEntries><BuildActionEntry buildForTesting="YES" buildForRunning="YES" buildForProfiling="YES" buildForArchiving="YES" buildForAnalyzing="YES"><BuildableReference BuildableIdentifier="primary" BlueprintIdentifier="{target}" BuildableName="Margin.app" BlueprintName="Margin" ReferencedContainer="container:Margin.xcodeproj"/></BuildActionEntry></BuildActionEntries></BuildAction><LaunchAction buildConfiguration="Debug" selectedDebuggerIdentifier="Xcode.DebuggerFoundation.Debugger.LLDB" selectedLauncherIdentifier="Xcode.IDEFoundation.Launcher.LLDB" launchStyle="0" useCustomWorkingDirectory="NO" ignoresPersistentStateOnLaunch="NO" debugDocumentVersioning="YES" debugServiceExtension="internal" allowLocationSimulation="YES"><BuildableProductRunnable runnableDebuggingMode="0"><BuildableReference BuildableIdentifier="primary" BlueprintIdentifier="{target}" BuildableName="Margin.app" BlueprintName="Margin" ReferencedContainer="container:Margin.xcodeproj"/></BuildableProductRunnable></LaunchAction><ArchiveAction buildConfiguration="Release" revealArchiveInOrganizer="YES"/></Scheme>''')
print(PROJECT)
