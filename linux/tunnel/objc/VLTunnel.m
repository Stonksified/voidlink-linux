// VLTunnel: VoidLink's built-in remote tunnel (embedded Tailscale, see tunnel.go).
//
// - Starts at launch unless the user default vlTunnelEnabled is NO.
// - The first time, asks the user to sign in to Tailscale once (opens the login page in Safari).
// - Adds 127.0.0.1 as the last address DiscoveryWorker tries for a paired PC, so the normal LAN/VPN
//   addresses still win whenever they answer. 127.0.0.1 is kept out of the host's saved address pool.
// - When a stream runs through the tunnel, shows the path (direct or relay) for a few seconds.
//
// Hooks are swizzled so upstream files stay unchanged.

#import <UIKit/UIKit.h>
#import <objc/runtime.h>
#import "DiscoveryWorker.h"
#import "TemporaryHost.h"
#import "StreamConfiguration.h"
#import "StreamFrameViewController.h"

extern int VLTunnelStart(char *dir, char *hostname);
extern void VLTunnelStop(void);
extern void VLTunnelSetTarget(char *name, char *addrs);
extern char *VLTunnelStatus(void);

static NSString *const kLoopback = @"127.0.0.1";
static BOOL gStarted, gPrompted, gTargetSet;

@interface VLTunnel : NSObject
@end

static NSDictionary *VLTunnelStatusDict(void) {
    if (!gStarted) return nil;
    char *s = VLTunnelStatus();
    if (!s) return nil;
    NSData *d = [NSData dataWithBytesNoCopy:s length:strlen(s) freeWhenDone:YES];
    return [NSJSONSerialization JSONObjectWithData:d options:0 error:nil];
}

static UIViewController *VLTopController(void) {
    UIWindow *win = nil;
    for (UIScene *sc in UIApplication.sharedApplication.connectedScenes) {
        if (![sc isKindOfClass:UIWindowScene.class]) continue;
        for (UIWindow *w in ((UIWindowScene *)sc).windows) if (w.isKeyWindow) win = w;
    }
    UIViewController *vc = win.rootViewController;
    while (vc.presentedViewController) vc = vc.presentedViewController;
    return vc;
}

static void VLToast(NSString *text) {
    dispatch_async(dispatch_get_main_queue(), ^{
        UIViewController *vc = VLTopController();
        if (!vc) return;
        UILabel *l = [UILabel new];
        l.text = [@"  " stringByAppendingFormat:@"%@  ", text];
        l.font = [UIFont systemFontOfSize:13 weight:UIFontWeightSemibold];
        l.textColor = UIColor.whiteColor;
        l.backgroundColor = [UIColor colorWithWhite:0 alpha:0.6];
        l.layer.cornerRadius = 8;
        l.clipsToBounds = YES;
        [l sizeToFit];
        CGRect f = l.frame;
        f.size.height += 10;
        f.origin = CGPointMake((vc.view.bounds.size.width - f.size.width) / 2, vc.view.safeAreaInsets.top + 12);
        l.frame = f;
        l.autoresizingMask = UIViewAutoresizingFlexibleLeftMargin | UIViewAutoresizingFlexibleRightMargin;
        l.userInteractionEnabled = NO;
        [vc.view addSubview:l];
        [UIView animateWithDuration:0.4 delay:4 options:0 animations:^{ l.alpha = 0; }
                         completion:^(BOOL _) { [l removeFromSuperview]; }];
    });
}

static NSString *VLPathText(NSDictionary *st) {
    NSString *path = st[@"path"];
    double ms = [st[@"latencyMs"] doubleValue];
    if ([path isEqualToString:@"direct"]) return [NSString stringWithFormat:@"Remote tunnel: direct, %.0f ms", ms];
    if ([path isEqualToString:@"relay"])
        return [NSString stringWithFormat:@"Remote tunnel: relayed via %@, %.0f ms", st[@"relay"], ms];
    return @"Remote tunnel";
}

static void VLMaybePromptLogin(void) {
    if (gPrompted) return;
    NSDictionary *st = VLTunnelStatusDict();
    NSString *url = st[@"authURL"];
    if (![st[@"state"] isEqualToString:@"NeedsLogin"] || url.length == 0) return;
    gPrompted = YES;
    dispatch_async(dispatch_get_main_queue(), ^{
        UIViewController *vc = VLTopController();
        if (!vc) { gPrompted = NO; return; }
        UIAlertController *a = [UIAlertController
            alertControllerWithTitle:@"Remote access"
                             message:@"VoidLink can reach your PC from other networks (e.g. eduroam) through its own "
                                     @"built-in Tailscale connection, with no VPN app. Sign in to Tailscale once to add "
                                     @"this device."
                      preferredStyle:UIAlertControllerStyleAlert];
        [a addAction:[UIAlertAction actionWithTitle:@"Sign in" style:UIAlertActionStyleDefault handler:^(id _) {
            gPrompted = NO; // ask again on return if the sign-in wasn't finished
            [UIApplication.sharedApplication openURL:[NSURL URLWithString:url] options:@{} completionHandler:nil];
        }]];
        [a addAction:[UIAlertAction actionWithTitle:@"Not now" style:UIAlertActionStyleCancel handler:nil]];
        [a addAction:[UIAlertAction actionWithTitle:@"Turn off remote access" style:UIAlertActionStyleDestructive
                                            handler:^(id _) {
            [NSUserDefaults.standardUserDefaults setBool:NO forKey:@"vlTunnelEnabled"];
            VLTunnelStop();
            gStarted = NO;
        }]];
        [vc presentViewController:a animated:YES completion:nil];
    });
}

static void VLTunnelLaunch(void) {
    NSUserDefaults *ud = NSUserDefaults.standardUserDefaults;
    if ([ud objectForKey:@"vlTunnelEnabled"] && ![ud boolForKey:@"vlTunnelEnabled"]) return;
    if (gStarted) return;
    NSURL *sup = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory
                                                      inDomains:NSUserDomainMask].firstObject;
    NSString *dir = [sup URLByAppendingPathComponent:@"VLTunnel"].path;
    NSString *name = UIDevice.currentDevice.userInterfaceIdiom == UIUserInterfaceIdiomPad ? @"voidlink-ipad"
                                                                                         : @"voidlink-iphone";
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        if (VLTunnelStart((char *)dir.fileSystemRepresentation, (char *)name.UTF8String) != 0) return;
        gStarted = YES;
        // The login URL appears a moment after start.
        for (int i = 0; i < 20 && !gPrompted; i++) {
            [NSThread sleepForTimeInterval:0.5];
            VLMaybePromptLogin();
        }
    });
}

#pragma mark - Hooks

static NSArray *(*origAddrList)(id, SEL);
static NSArray *VLAddrList(id self, SEL _cmd) {
    NSMutableArray *list = [origAddrList(self, _cmd) mutableCopy];
    [list removeObject:kLoopback];
    TemporaryHost *host = [self getHost];
    if (gStarted && host.pairState == PairStatePaired) {
        if (!gTargetSet) {
            gTargetSet = YES;
            VLTunnelSetTarget((char *)(host.name ?: @"").UTF8String,
                              (char *)[list componentsJoinedByString:@","].UTF8String);
        }
        [list addObject:kLoopback];
    }
    return list;
}

static void (*origRemember)(id, SEL, NSString *);
static void VLRemember(id self, SEL _cmd, NSString *address) {
    if ([address isEqualToString:kLoopback]) return; // don't persist the tunnel as a host address
    origRemember(self, _cmd, address);
}

static void (*origStreamAppear)(id, SEL, BOOL);
static void VLStreamAppear(StreamFrameViewController *self, SEL _cmd, BOOL animated) {
    origStreamAppear(self, _cmd, animated);
    if (![self.streamConfig.host isEqualToString:kLoopback]) return;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(1.5 * NSEC_PER_SEC)),
                   dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        NSDictionary *st = VLTunnelStatusDict();
        if (st) VLToast(VLPathText(st));
    });
}

static void VLSwizzle(Class c, SEL sel, IMP imp, IMP *orig) {
    Method m = class_getInstanceMethod(c, sel);
    if (!m) { NSLog(@"[VLTunnel] missing %@", NSStringFromSelector(sel)); return; }
    *orig = method_setImplementation(m, imp);
}

@implementation VLTunnel
+ (void)load {
    VLSwizzle(NSClassFromString(@"DiscoveryWorker"), @selector(getHostAddressList), (IMP)VLAddrList,
              (IMP *)&origAddrList);
    VLSwizzle(NSClassFromString(@"TemporaryHost"), @selector(rememberAddress:), (IMP)VLRemember,
              (IMP *)&origRemember);
    VLSwizzle(NSClassFromString(@"StreamFrameViewController"), @selector(viewDidAppear:), (IMP)VLStreamAppear,
              (IMP *)&origStreamAppear);
    [NSNotificationCenter.defaultCenter addObserverForName:UIApplicationDidFinishLaunchingNotification object:nil
                                                     queue:nil usingBlock:^(NSNotification *_) { VLTunnelLaunch(); }];
    // Back from Safari: ask again if the sign-in wasn't finished ("Not now" isn't repeated this launch).
    [NSNotificationCenter.defaultCenter addObserverForName:UIApplicationDidBecomeActiveNotification object:nil
                                                     queue:nil usingBlock:^(NSNotification *_) {
        VLTunnelLaunch();
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{ VLMaybePromptLogin(); });
    }];
}
@end
