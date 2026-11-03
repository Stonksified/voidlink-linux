// Runtime storyboard interpreter, standing in for ibtool (which only runs on macOS).
//
// The app ships the .storyboard XML. UIStoryboard, -[UIViewController loadView],
// -storyboard and -performSegueWithIdentifier:sender: are swizzled so app code runs unchanged.
// Only the element types VoidLink's storyboards use are implemented; anything else logs and
// falls back to a plain UIView so a missing feature is visible instead of fatal.

#import <UIKit/UIKit.h>
#import <objc/runtime.h>
#import <objc/message.h>

// iOS redacts NSLog arguments in the system log, so diagnostics also go to Documents/vl-trace.log.
void VLTrace(NSString *format, ...) {
    va_list args;
    va_start(args, format);
    NSString *msg = [[NSString alloc] initWithFormat:format arguments:args];
    va_end(args);
    static FILE *f;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        NSString *dir = NSSearchPathForDirectoriesInDomains(NSDocumentDirectory, NSUserDomainMask, YES).firstObject;
        f = fopen([dir stringByAppendingPathComponent:@"vl-trace.log"].fileSystemRepresentation, "w");
    });
    NSLog(@"%@", msg);
    if (f) {
        fprintf(f, "%.3f %s\n", CFAbsoluteTimeGetCurrent(), msg.UTF8String);
        fflush(f);
    }
}

#define VLLog(fmt, ...) VLTrace(@"[VLStoryboard] " fmt, ##__VA_ARGS__)

@interface VLNode : NSObject
@property (nonatomic, copy) NSString *tag;
@property (nonatomic, copy) NSDictionary<NSString *, NSString *> *attrs;
@property (nonatomic, strong) NSMutableArray<VLNode *> *children;
@property (nonatomic, weak) VLNode *parent;
- (NSString *)a:(NSString *)name;
- (BOOL)yes:(NSString *)name;
- (VLNode *)child:(NSString *)tag;
- (VLNode *)childWithKey:(NSString *)key;
@end

@implementation VLNode
- (NSString *)a:(NSString *)name { return self.attrs[name]; }
- (BOOL)yes:(NSString *)name { return [self.attrs[name] isEqualToString:@"YES"]; }
- (VLNode *)child:(NSString *)tag {
    for (VLNode *c in self.children) if ([c.tag isEqualToString:tag]) return c;
    return nil;
}
- (VLNode *)childWithKey:(NSString *)key {
    for (VLNode *c in self.children) if ([[c a:@"key"] isEqualToString:key]) return c;
    return nil;
}
@end

@interface VLParser : NSObject <NSXMLParserDelegate>
@property (nonatomic, strong) VLNode *root;
@property (nonatomic, strong) VLNode *cur;
@end

@implementation VLParser
- (void)parser:(NSXMLParser *)p didStartElement:(NSString *)el namespaceURI:(NSString *)n qualifiedName:(NSString *)q attributes:(NSDictionary *)attrs {
    VLNode *node = [VLNode new];
    node.tag = el;
    node.attrs = attrs;
    node.children = [NSMutableArray new];
    node.parent = self.cur;
    if (self.cur) [self.cur.children addObject:node];
    else self.root = node;
    self.cur = node;
}
- (void)parser:(NSXMLParser *)p didEndElement:(NSString *)el namespaceURI:(NSString *)n qualifiedName:(NSString *)q {
    self.cur = self.cur.parent;
}
@end

@class VLStoryboard;

static const void *kSceneKey = &kSceneKey;
static const void *kBoardKey = &kBoardKey;
static const void *kObjectsKey = &kObjectsKey;
static const void *kNavItemKey = &kNavItemKey;

@interface VLStoryboard : UIStoryboard
@property (nonatomic, strong) VLNode *doc;
@property (nonatomic, strong) NSMutableDictionary<NSString *, VLNode *> *scenesByObjectId;
- (UIViewController *)makeViewController:(VLNode *)node;
@end

#pragma mark - Value decoding

static UIColor *VLColor(VLNode *n) {
    if (!n) return nil;
    NSString *sys = [n a:@"systemColor"] ?: [n a:@"cocoaTouchSystemColor"];
    if (sys) {
        SEL s = NSSelectorFromString(sys);
        if ([UIColor respondsToSelector:s]) return ((UIColor *(*)(id, SEL))objc_msgSend)([UIColor class], s);
        VLLog(@"unknown system color %@", sys);
        return nil;
    }
    CGFloat alpha = [n a:@"alpha"] ? [n a:@"alpha"].doubleValue : 1.0;
    if ([n a:@"white"]) return [UIColor colorWithWhite:[n a:@"white"].doubleValue alpha:alpha];
    if ([n a:@"red"]) {
        CGFloat r = [n a:@"red"].doubleValue, g = [n a:@"green"].doubleValue, b = [n a:@"blue"].doubleValue;
        if ([[n a:@"customColorSpace"] isEqualToString:@"displayP3"]) return [UIColor colorWithDisplayP3Red:r green:g blue:b alpha:alpha];
        return [UIColor colorWithRed:r green:g blue:b alpha:alpha];
    }
    return nil;
}

static UIFont *VLFont(VLNode *n) {
    if (!n) return nil;
    CGFloat size = ([n a:@"pointSize"] ?: [n a:@"size"]).doubleValue;
    NSString *name = [n a:@"name"];
    if (name && ![name hasPrefix:@".SF"]) {
        UIFont *f = [UIFont fontWithName:name size:size];
        if (f) return f;
    }
    NSString *type = [n a:@"type"];
    NSString *weight = [n a:@"weight"];
    if ([type isEqualToString:@"boldSystem"]) return [UIFont boldSystemFontOfSize:size];
    if ([type isEqualToString:@"italicSystem"]) return [UIFont italicSystemFontOfSize:size];
    if (weight) {
        NSDictionary *w = @{@"thin": @(UIFontWeightThin), @"light": @(UIFontWeightLight), @"medium": @(UIFontWeightMedium),
                            @"semibold": @(UIFontWeightSemibold), @"bold": @(UIFontWeightBold), @"heavy": @(UIFontWeightHeavy),
                            @"black": @(UIFontWeightBlack), @"ultraLight": @(UIFontWeightUltraLight)};
        if (w[weight]) return [UIFont systemFontOfSize:size weight:[w[weight] doubleValue]];
    }
    return [UIFont systemFontOfSize:size];
}

static NSInteger VLEnum(NSString *v, NSDictionary<NSString *, NSNumber *> *map, NSInteger dflt) {
    NSNumber *n = v ? map[v] : nil;
    return n ? n.integerValue : dflt;
}

static NSTextAlignment VLTextAlign(NSString *v) {
    return VLEnum(v, @{@"left": @(NSTextAlignmentLeft), @"center": @(NSTextAlignmentCenter), @"right": @(NSTextAlignmentRight),
                       @"justified": @(NSTextAlignmentJustified), @"natural": @(NSTextAlignmentNatural)}, NSTextAlignmentNatural);
}

static NSLineBreakMode VLLineBreak(NSString *v) {
    return VLEnum(v, @{@"wordWrap": @(NSLineBreakByWordWrapping), @"characterWrap": @(NSLineBreakByCharWrapping),
                       @"clip": @(NSLineBreakByClipping), @"headTruncation": @(NSLineBreakByTruncatingHead),
                       @"tailTruncation": @(NSLineBreakByTruncatingTail), @"middleTruncation": @(NSLineBreakByTruncatingMiddle)},
                  NSLineBreakByTruncatingTail);
}

static UIImage *VLImage(NSString *name, NSString *catalog) {
    if (!name) return nil;
    if ([catalog isEqualToString:@"system"]) return [UIImage systemImageNamed:name];
    return [UIImage imageNamed:name];
}

static NSAttributedString *VLAttributedText(VLNode *n) {
    NSMutableAttributedString *s = [NSMutableAttributedString new];
    for (VLNode *c in n.children) {
        if (![c.tag isEqualToString:@"fragment"] || ![c a:@"content"]) continue;
        NSMutableDictionary *attrs = [NSMutableDictionary new];
        VLNode *fontNode = [[c child:@"attributes"] childWithKey:@"NSFont"];
        UIFont *font = VLFont(fontNode);
        if (font) attrs[NSFontAttributeName] = font;
        [s appendAttributedString:[[NSAttributedString alloc] initWithString:[c a:@"content"] attributes:attrs]];
    }
    return s;
}

static NSLayoutAttribute VLLayoutAttr(NSString *v) {
    return VLEnum(v, @{@"left": @(NSLayoutAttributeLeft), @"right": @(NSLayoutAttributeRight), @"top": @(NSLayoutAttributeTop),
                       @"bottom": @(NSLayoutAttributeBottom), @"leading": @(NSLayoutAttributeLeading), @"trailing": @(NSLayoutAttributeTrailing),
                       @"width": @(NSLayoutAttributeWidth), @"height": @(NSLayoutAttributeHeight), @"centerX": @(NSLayoutAttributeCenterX),
                       @"centerY": @(NSLayoutAttributeCenterY), @"baseline": @(NSLayoutAttributeBaseline),
                       @"topMargin": @(NSLayoutAttributeTopMargin), @"bottomMargin": @(NSLayoutAttributeBottomMargin),
                       @"leadingMargin": @(NSLayoutAttributeLeadingMargin), @"trailingMargin": @(NSLayoutAttributeTrailingMargin)},
                  NSLayoutAttributeNotAnAttribute);
}

static Class VLClass(VLNode *n, Class fallback) {
    NSString *custom = [n a:@"customClass"];
    if (!custom) return fallback;
    Class c = NSClassFromString(custom);
    if (!c) c = NSClassFromString([NSString stringWithFormat:@"%@.%@", [n a:@"customModule"] ?: @"VoidLink", custom]);
    if (!c) VLLog(@"class %@ not found, using %@", custom, fallback);
    return c ?: fallback;
}

#pragma mark - View construction

// Holds everything created while loading one scene so connections can be resolved afterwards.
@interface VLLoad : NSObject
@property (nonatomic, strong) NSMutableDictionary<NSString *, id> *objects;
@property (nonatomic, strong) NSMutableArray<VLNode *> *withConnections;
@property (nonatomic, strong) NSMutableArray<NSArray *> *constraintOwners; // @[view, node]
@property (nonatomic, strong) NSMutableArray *awake;
@end
@implementation VLLoad
@end

static void VLBuildChildren(VLNode *node, UIView *view, VLLoad *L);

static UICollectionViewFlowLayout *VLFlowLayout(VLNode *collectionViewNode) {
    UICollectionViewFlowLayout *lay = [UICollectionViewFlowLayout new];
    VLNode *ln = [collectionViewNode childWithKey:@"collectionViewLayout"];
    if (ln) {
        lay.minimumLineSpacing = [ln a:@"minimumLineSpacing"].doubleValue;
        lay.minimumInteritemSpacing = [ln a:@"minimumInteritemSpacing"].doubleValue;
        VLNode *is = [ln childWithKey:@"itemSize"];
        if (is) lay.itemSize = CGSizeMake([is a:@"width"].doubleValue, [is a:@"height"].doubleValue);
        VLNode *si = [ln childWithKey:@"sectionInset"];
        if (si) lay.sectionInset = UIEdgeInsetsMake([si a:@"minY"].doubleValue, [si a:@"minX"].doubleValue, [si a:@"maxY"].doubleValue, [si a:@"maxX"].doubleValue);
    }
    return lay;
}

static UIView *VLAllocView(VLNode *n) {
    NSString *t = n.tag;
    CGRect frame = CGRectZero;
    VLNode *rect = [n childWithKey:@"frame"];
    if (rect) frame = CGRectMake([rect a:@"x"].doubleValue, [rect a:@"y"].doubleValue, [rect a:@"width"].doubleValue, [rect a:@"height"].doubleValue);

    if ([t isEqualToString:@"collectionView"]) {
        return [[VLClass(n, [UICollectionView class]) alloc] initWithFrame:frame collectionViewLayout:VLFlowLayout(n)];
    }
    if ([t isEqualToString:@"collectionViewCell"]) return [[VLClass(n, [UICollectionViewCell class]) alloc] initWithFrame:frame];
    if ([t isEqualToString:@"button"]) {
        Class c = VLClass(n, [UIButton class]);
        UIButtonType bt = VLEnum([n a:@"buttonType"], @{@"system": @(UIButtonTypeSystem), @"roundedRect": @(UIButtonTypeSystem),
                                                        @"custom": @(UIButtonTypeCustom), @"infoLight": @(UIButtonTypeInfoLight),
                                                        @"infoDark": @(UIButtonTypeInfoDark), @"contactAdd": @(UIButtonTypeContactAdd)},
                                 UIButtonTypeCustom);
        UIButton *b = [c buttonWithType:bt];
        b.frame = frame;
        return b;
    }
    if ([t isEqualToString:@"activityIndicatorView"]) {
        NSString *style = [n a:@"style"];
        UIActivityIndicatorViewStyle s = [style isEqualToString:@"large"] || [style isEqualToString:@"whiteLarge"] ? UIActivityIndicatorViewStyleLarge : UIActivityIndicatorViewStyleMedium;
        UIActivityIndicatorView *a = [[VLClass(n, [UIActivityIndicatorView class]) alloc] initWithActivityIndicatorStyle:s];
        a.frame = frame;
        return a;
    }
    Class dflt = nil;
    if ([t isEqualToString:@"view"]) dflt = [UIView class];
    else if ([t isEqualToString:@"stackView"]) dflt = [UIStackView class];
    else if ([t isEqualToString:@"label"]) dflt = [UILabel class];
    else if ([t isEqualToString:@"textField"]) dflt = [UITextField class];
    else if ([t isEqualToString:@"slider"]) dflt = [UISlider class];
    else if ([t isEqualToString:@"segmentedControl"]) dflt = [UISegmentedControl class];
    else if ([t isEqualToString:@"imageView"]) dflt = [UIImageView class];
    else if ([t isEqualToString:@"navigationBar"]) dflt = [UINavigationBar class];
    else if ([t isEqualToString:@"scrollView"]) dflt = [UIScrollView class];
    else { VLLog(@"unhandled view element <%@>", t); dflt = [UIView class]; }
    return [[VLClass(n, dflt) alloc] initWithFrame:frame];
}

static void VLApplyCommon(VLNode *n, UIView *v) {
    NSString *s;
    if ((s = [n a:@"translatesAutoresizingMaskIntoConstraints"])) v.translatesAutoresizingMaskIntoConstraints = s.boolValue;
    if ([n a:@"clipsSubviews"]) v.clipsToBounds = [n yes:@"clipsSubviews"];
    if ([n a:@"userInteractionEnabled"]) v.userInteractionEnabled = [n yes:@"userInteractionEnabled"];
    if ([n a:@"multipleTouchEnabled"]) v.multipleTouchEnabled = [n yes:@"multipleTouchEnabled"];
    if ([n a:@"opaque"]) v.opaque = [n yes:@"opaque"];
    if ([n a:@"hidden"]) v.hidden = [n yes:@"hidden"];
    if ([n a:@"autoresizesSubviews"]) v.autoresizesSubviews = [n yes:@"autoresizesSubviews"];
    if ((s = [n a:@"alpha"])) v.alpha = s.doubleValue;
    if ((s = [n a:@"tag"])) v.tag = s.integerValue;
    if ((s = [n a:@"contentMode"])) {
        v.contentMode = VLEnum(s, @{@"scaleToFill": @(UIViewContentModeScaleToFill), @"scaleAspectFit": @(UIViewContentModeScaleAspectFit),
                                    @"scaleAspectFill": @(UIViewContentModeScaleAspectFill), @"redraw": @(UIViewContentModeRedraw),
                                    @"center": @(UIViewContentModeCenter), @"top": @(UIViewContentModeTop), @"bottom": @(UIViewContentModeBottom),
                                    @"left": @(UIViewContentModeLeft), @"right": @(UIViewContentModeRight)}, UIViewContentModeScaleToFill);
    }
    if ((s = [n a:@"horizontalHuggingPriority"])) [v setContentHuggingPriority:s.floatValue forAxis:UILayoutConstraintAxisHorizontal];
    if ((s = [n a:@"verticalHuggingPriority"])) [v setContentHuggingPriority:s.floatValue forAxis:UILayoutConstraintAxisVertical];
    if ((s = [n a:@"horizontalCompressionResistancePriority"])) [v setContentCompressionResistancePriority:s.floatValue forAxis:UILayoutConstraintAxisHorizontal];
    if ((s = [n a:@"verticalCompressionResistancePriority"])) [v setContentCompressionResistancePriority:s.floatValue forAxis:UILayoutConstraintAxisVertical];

    VLNode *mask = [n childWithKey:@"autoresizingMask"];
    if (mask) {
        UIViewAutoresizing m = UIViewAutoresizingNone;
        if ([mask yes:@"widthSizable"]) m |= UIViewAutoresizingFlexibleWidth;
        if ([mask yes:@"heightSizable"]) m |= UIViewAutoresizingFlexibleHeight;
        if ([mask yes:@"flexibleMinX"]) m |= UIViewAutoresizingFlexibleLeftMargin;
        if ([mask yes:@"flexibleMaxX"]) m |= UIViewAutoresizingFlexibleRightMargin;
        if ([mask yes:@"flexibleMinY"]) m |= UIViewAutoresizingFlexibleTopMargin;
        if ([mask yes:@"flexibleMaxY"]) m |= UIViewAutoresizingFlexibleBottomMargin;
        v.autoresizingMask = m;
    }
    UIColor *c;
    if ((c = VLColor([n childWithKey:@"backgroundColor"]))) v.backgroundColor = c;
    if ((c = VLColor([n childWithKey:@"tintColor"]))) v.tintColor = c;
    VLNode *acc = [n childWithKey:@"accessibilityConfiguration"];
    if (acc && [acc a:@"identifier"]) v.accessibilityIdentifier = [acc a:@"identifier"];
}

static void VLApplySpecific(VLNode *n, UIView *v) {
    NSString *s;
    if ([v isKindOfClass:[UILabel class]]) {
        UILabel *l = (UILabel *)v;
        l.text = [n a:@"text"];
        l.textAlignment = VLTextAlign([n a:@"textAlignment"]);
        l.lineBreakMode = VLLineBreak([n a:@"lineBreakMode"]);
        if ((s = [n a:@"numberOfLines"])) l.numberOfLines = s.integerValue;
        l.adjustsFontSizeToFitWidth = [n yes:@"adjustsFontSizeToFit"];
        if ((s = [n a:@"minimumScaleFactor"])) l.minimumScaleFactor = s.doubleValue;
        UIFont *f = VLFont([n childWithKey:@"fontDescription"]);
        if (f) l.font = f;
        UIColor *c = VLColor([n childWithKey:@"textColor"]);
        if (c) l.textColor = c;
    } else if ([v isKindOfClass:[UITextField class]]) {
        UITextField *t = (UITextField *)v;
        t.text = [n a:@"text"];
        t.placeholder = [n a:@"placeholder"];
        t.textAlignment = VLTextAlign([n a:@"textAlignment"]);
        t.borderStyle = VLEnum([n a:@"borderStyle"], @{@"roundedRect": @(UITextBorderStyleRoundedRect), @"line": @(UITextBorderStyleLine), @"bezel": @(UITextBorderStyleBezel)}, UITextBorderStyleNone);
        if ((s = [n a:@"minimumFontSize"])) t.minimumFontSize = s.doubleValue;
        UIFont *f = VLFont([n childWithKey:@"fontDescription"]);
        if (f) t.font = f;
        UIColor *c = VLColor([n childWithKey:@"textColor"]);
        if (c) t.textColor = c;
    } else if ([v isKindOfClass:[UISlider class]]) {
        UISlider *sl = (UISlider *)v;
        if ((s = [n a:@"minValue"])) sl.minimumValue = s.floatValue;
        if ((s = [n a:@"maxValue"])) sl.maximumValue = s.floatValue;
        if ((s = [n a:@"value"])) sl.value = s.floatValue;
        UIColor *c;
        if ((c = VLColor([n childWithKey:@"minimumTrackTintColor"]))) sl.minimumTrackTintColor = c;
        if ((c = VLColor([n childWithKey:@"maximumTrackTintColor"]))) sl.maximumTrackTintColor = c;
    } else if ([v isKindOfClass:[UISegmentedControl class]]) {
        UISegmentedControl *sc = (UISegmentedControl *)v;
        NSInteger i = 0;
        for (VLNode *seg in [n child:@"segments"].children) {
            if ([seg a:@"image"]) [sc insertSegmentWithImage:VLImage([seg a:@"image"], [seg a:@"catalog"]) atIndex:i animated:NO];
            else [sc insertSegmentWithTitle:[seg a:@"title"] atIndex:i animated:NO];
            i++;
        }
        if ((s = [n a:@"selectedSegmentIndex"])) sc.selectedSegmentIndex = s.integerValue;
        sc.apportionsSegmentWidthsByContent = [n yes:@"apportionsSegmentWidthsByContent"];
        UIColor *selected = VLColor([n childWithKey:@"selectedSegmentTintColor"]);
        if (selected) sc.selectedSegmentTintColor = selected;
    } else if ([v isKindOfClass:[UIImageView class]]) {
        ((UIImageView *)v).image = VLImage([n a:@"image"], [n a:@"catalog"]);
    } else if ([v isKindOfClass:[UIStackView class]]) {
        UIStackView *st = (UIStackView *)v;
        st.axis = [[n a:@"axis"] isEqualToString:@"vertical"] ? UILayoutConstraintAxisVertical : UILayoutConstraintAxisHorizontal;
        if ((s = [n a:@"spacing"])) st.spacing = s.doubleValue;
        st.distribution = VLEnum([n a:@"distribution"], @{@"fill": @(UIStackViewDistributionFill), @"fillEqually": @(UIStackViewDistributionFillEqually),
                                                          @"fillProportionally": @(UIStackViewDistributionFillProportionally),
                                                          @"equalSpacing": @(UIStackViewDistributionEqualSpacing), @"equalCentering": @(UIStackViewDistributionEqualCentering)},
                                 UIStackViewDistributionFill);
        st.alignment = VLEnum([n a:@"alignment"], @{@"fill": @(UIStackViewAlignmentFill), @"leading": @(UIStackViewAlignmentLeading), @"top": @(UIStackViewAlignmentTop),
                                                    @"center": @(UIStackViewAlignmentCenter), @"trailing": @(UIStackViewAlignmentTrailing),
                                                    @"bottom": @(UIStackViewAlignmentBottom), @"firstBaseline": @(UIStackViewAlignmentFirstBaseline)},
                              UIStackViewAlignmentFill);
    } else if ([v isKindOfClass:[UIActivityIndicatorView class]]) {
        if ([n yes:@"animating"]) [(UIActivityIndicatorView *)v startAnimating];
    } else if ([v isKindOfClass:[UINavigationBar class]]) {
        UINavigationBar *b = (UINavigationBar *)v;
        if ([[n a:@"barStyle"] isEqualToString:@"black"]) b.barStyle = UIBarStyleBlack;
        if ([n a:@"translucent"]) b.translucent = [n yes:@"translucent"];
    }
    if ([v isKindOfClass:[UIControl class]]) {
        UIControl *c = (UIControl *)v;
        if ((s = [n a:@"contentHorizontalAlignment"])) {
            c.contentHorizontalAlignment = VLEnum(s, @{@"center": @(UIControlContentHorizontalAlignmentCenter), @"left": @(UIControlContentHorizontalAlignmentLeft),
                                                       @"right": @(UIControlContentHorizontalAlignmentRight), @"fill": @(UIControlContentHorizontalAlignmentFill),
                                                       @"leading": @(UIControlContentHorizontalAlignmentLeading), @"trailing": @(UIControlContentHorizontalAlignmentTrailing)},
                                                  UIControlContentHorizontalAlignmentCenter);
        }
        if ((s = [n a:@"contentVerticalAlignment"])) {
            c.contentVerticalAlignment = VLEnum(s, @{@"center": @(UIControlContentVerticalAlignmentCenter), @"top": @(UIControlContentVerticalAlignmentTop),
                                                     @"bottom": @(UIControlContentVerticalAlignmentBottom), @"fill": @(UIControlContentVerticalAlignmentFill)},
                                                UIControlContentVerticalAlignmentCenter);
        }
    }
    if ([v isKindOfClass:[UIButton class]]) {
        UIButton *b = (UIButton *)v;
        for (VLNode *st in b ? n.children : @[]) {
            if ([st.tag isEqualToString:@"state"]) {
                NSString *k = [st a:@"key"];
                UIControlState cs = [k isEqualToString:@"highlighted"] ? UIControlStateHighlighted : [k isEqualToString:@"disabled"] ? UIControlStateDisabled : [k isEqualToString:@"selected"] ? UIControlStateSelected : UIControlStateNormal;
                if ([st a:@"title"]) [b setTitle:[st a:@"title"] forState:cs];
                VLNode *at = [st childWithKey:@"attributedTitle"];
                if (at) [b setAttributedTitle:VLAttributedText(at) forState:cs];
                VLNode *ir = [st childWithKey:@"image"];
                UIImage *img = ir ? VLImage([ir a:@"image"], [ir a:@"catalog"]) : VLImage([st a:@"image"], [st a:@"catalog"]);
                if (img) [b setImage:img forState:cs];
                UIColor *tc = VLColor([st childWithKey:@"titleColor"]);
                if (tc) [b setTitleColor:tc forState:cs];
                VLNode *sym = [st childWithKey:@"preferredSymbolConfiguration"];
                if (sym && img && [sym a:@"weight"]) {
                    NSDictionary *w = @{@"light": @(UIImageSymbolWeightLight), @"regular": @(UIImageSymbolWeightRegular), @"medium": @(UIImageSymbolWeightMedium),
                                        @"semibold": @(UIImageSymbolWeightSemibold), @"bold": @(UIImageSymbolWeightBold), @"heavy": @(UIImageSymbolWeightHeavy)};
                    if (w[[sym a:@"weight"]]) [b setPreferredSymbolConfiguration:[UIImageSymbolConfiguration configurationWithWeight:[w[[sym a:@"weight"]] integerValue]] forImageInState:cs];
                }
            } else if ([st.tag isEqualToString:@"buttonConfiguration"]) {
                NSString *style = [st a:@"style"];
                UIButtonConfiguration *cfg = [style isEqualToString:@"filled"] ? [UIButtonConfiguration filledButtonConfiguration]
                    : [style isEqualToString:@"tinted"] ? [UIButtonConfiguration tintedButtonConfiguration]
                    : [style isEqualToString:@"gray"] ? [UIButtonConfiguration grayButtonConfiguration]
                    : [UIButtonConfiguration plainButtonConfiguration];
                VLNode *at = [st childWithKey:@"attributedTitle"];
                if (at) cfg.attributedTitle = [[NSAttributedString alloc] initWithAttributedString:VLAttributedText(at)];
                else if ([st a:@"title"]) cfg.title = [st a:@"title"];
                UIColor *fg = VLColor([st childWithKey:@"baseForegroundColor"]);
                if (fg) cfg.baseForegroundColor = fg;
                UIColor *bg = VLColor([st childWithKey:@"baseBackgroundColor"]);
                if (bg) cfg.baseBackgroundColor = bg;
                b.configuration = cfg;
            }
        }
        if ((s = [n a:@"lineBreakMode"])) b.titleLabel.lineBreakMode = VLLineBreak(s);
    }
}

static id VLMakeView(VLNode *n, VLLoad *L) {
    UIView *v = VLAllocView(n);
    if ([n a:@"id"]) L.objects[[n a:@"id"]] = v;
    VLApplyCommon(n, v);
    VLApplySpecific(n, v);
    VLBuildChildren(n, v, L);
    [L.awake addObject:v];
    return v;
}

static void VLBuildChildren(VLNode *n, UIView *view, VLLoad *L) {
    UIView *host = view;
    VLNode *contentView = [n childWithKey:@"contentView"];
    if (contentView && [view isKindOfClass:[UICollectionViewCell class]]) {
        host = ((UICollectionViewCell *)view).contentView;
        if ([contentView a:@"id"]) L.objects[[contentView a:@"id"]] = host;
        VLBuildChildren(contentView, host, L);
    }
    for (VLNode *c in n.children) {
        if ([c.tag isEqualToString:@"subviews"]) {
            for (VLNode *sv in c.children) {
                UIView *child = VLMakeView(sv, L);
                if ([host isKindOfClass:[UIStackView class]]) [(UIStackView *)host addArrangedSubview:child];
                else [host addSubview:child];
            }
        } else if ([c.tag isEqualToString:@"constraints"]) {
            [L.constraintOwners addObject:@[host, c]];
        } else if ([c.tag isEqualToString:@"connections"]) {
            [L.withConnections addObject:n];
        } else if ([c.tag isEqualToString:@"cells"] && [view isKindOfClass:[UICollectionView class]]) {
            for (VLNode *cell in c.children) {
                [(UICollectionView *)view registerClass:VLClass(cell, [UICollectionViewCell class]) forCellWithReuseIdentifier:[cell a:@"reuseIdentifier"]];
            }
        }
    }
}

static void VLAddConstraints(VLLoad *L) {
    for (NSArray *pair in L.constraintOwners) {
        UIView *owner = pair[0];
        VLNode *cs = pair[1];
        NSMutableArray *out = [NSMutableArray new];
        for (VLNode *c in cs.children) {
            id first = [c a:@"firstItem"] ? L.objects[[c a:@"firstItem"]] : owner;
            id second = [c a:@"secondItem"] ? L.objects[[c a:@"secondItem"]] : nil;
            NSLayoutAttribute fa = VLLayoutAttr([c a:@"firstAttribute"]);
            NSLayoutAttribute sa = [c a:@"secondAttribute"] ? VLLayoutAttr([c a:@"secondAttribute"]) : NSLayoutAttributeNotAnAttribute;
            // In IB's format a missing firstItem with a secondItem still means "the owning view".
            if (!first || ([c a:@"secondItem"] && !second)) {
                VLLog(@"constraint %@ references an unknown item", [c a:@"id"]);
                continue;
            }
            NSLayoutRelation rel = VLEnum([c a:@"relation"], @{@"greaterThanOrEqual": @(NSLayoutRelationGreaterThanOrEqual), @"lessThanOrEqual": @(NSLayoutRelationLessThanOrEqual)}, NSLayoutRelationEqual);
            CGFloat mult = 1.0;
            NSString *m = [c a:@"multiplier"];
            if (m) {
                NSArray *parts = [m componentsSeparatedByString:@":"];
                mult = parts.count == 2 ? [parts[0] doubleValue] / [parts[1] doubleValue] : m.doubleValue;
            }
            NSLayoutConstraint *lc = [NSLayoutConstraint constraintWithItem:first attribute:fa relatedBy:rel toItem:second attribute:sa multiplier:mult constant:[c a:@"constant"].doubleValue];
            if ([c a:@"priority"]) lc.priority = [c a:@"priority"].floatValue;
            if ([c a:@"id"]) L.objects[[c a:@"id"]] = lc;
            [out addObject:lc];
        }
        [NSLayoutConstraint activateConstraints:out];
    }
}

static UIControlEvents VLEvent(NSString *v) {
    return VLEnum(v, @{@"touchUpInside": @(UIControlEventTouchUpInside), @"touchDown": @(UIControlEventTouchDown), @"valueChanged": @(UIControlEventValueChanged),
                       @"primaryActionTriggered": @(UIControlEventPrimaryActionTriggered), @"editingDidEnd": @(UIControlEventEditingDidEnd),
                       @"editingChanged": @(UIControlEventEditingChanged), @"editingDidBegin": @(UIControlEventEditingDidBegin),
                       @"touchUpOutside": @(UIControlEventTouchUpOutside), @"touchCancel": @(UIControlEventTouchCancel),
                       @"touchDragInside": @(UIControlEventTouchDragInside), @"editingDidEndOnExit": @(UIControlEventEditingDidEndOnExit)},
                  UIControlEventTouchUpInside);
}

static void VLConnect(VLNode *owner, VLLoad *L) {
    id source = L.objects[[owner a:@"id"]];
    for (VLNode *conn in [owner child:@"connections"].children) {
        id dest = L.objects[[conn a:@"destination"]];
        if ([conn.tag isEqualToString:@"outlet"]) {
            NSString *prop = [conn a:@"property"];
            if ([prop isEqualToString:@"navigationItem"]) continue; // configured directly on the controller
            if (!source || !dest) { VLLog(@"outlet %@ has no %@", prop, source ? @"destination" : @"source"); continue; }
            @try { [source setValue:dest forKey:prop]; }
            @catch (NSException *e) { VLLog(@"outlet %@ on %@: %@", prop, [source class], e.reason); }
        } else if ([conn.tag isEqualToString:@"action"]) {
            if ([source isKindOfClass:[UIControl class]]) {
                [(UIControl *)source addTarget:dest action:NSSelectorFromString([conn a:@"selector"]) forControlEvents:VLEvent([conn a:@"eventType"])];
            } else if ([source isKindOfClass:[UIBarButtonItem class]]) {
                ((UIBarButtonItem *)source).target = dest;
                ((UIBarButtonItem *)source).action = NSSelectorFromString([conn a:@"selector"]);
            }
        }
    }
}

// Scene-level objects and the controller's navigation item are registered in L.objects up front.
static void VLConfigureNavigationItem(VLNode *item, UINavigationItem *ni, VLLoad *L) {
    if (!item) return;
    if ([item a:@"id"]) L.objects[[item a:@"id"]] = ni;
    if ([item a:@"title"]) ni.title = [item a:@"title"];
    NSMutableArray *left = [NSMutableArray new];
    for (VLNode *group in item.children) {
        NSArray *nodes = nil;
        if ([group.tag isEqualToString:@"barButtonItem"]) nodes = @[group];
        else if ([group.tag isEqualToString:@"leftBarButtonItems"]) nodes = group.children;
        for (VLNode *bb in nodes) {
            UIBarButtonItem *b = [[UIBarButtonItem alloc] initWithTitle:[bb a:@"title"] ?: @"" style:UIBarButtonItemStylePlain target:nil action:nil];
            if ([bb a:@"id"]) L.objects[[bb a:@"id"]] = b;
            if ([[bb a:@"key"] isEqualToString:@"rightBarButtonItem"]) ni.rightBarButtonItem = b;
            else [left addObject:b];
            if ([bb child:@"connections"]) [L.withConnections addObject:bb];
        }
    }
    if (left.count) ni.leftBarButtonItems = left;
}

// What a controller's view will fill: the app's window, which can be smaller than the screen.
static CGRect VLContainerBounds(void) {
    for (UIScene *scene in UIApplication.sharedApplication.connectedScenes) {
        if (![scene isKindOfClass:[UIWindowScene class]]) continue;
        UIWindowScene *windowScene = (UIWindowScene *)scene;
        for (UIWindow *w in windowScene.windows) if (w.isKeyWindow) return w.bounds;
        return windowScene.coordinateSpace.bounds;
    }
    return UIScreen.mainScreen.bounds;
}

static void VLLoadSceneView(UIViewController *vc, VLNode *vcNode) {
    VLLoad *L = [VLLoad new];
    L.objects = [NSMutableDictionary new];
    L.withConnections = [NSMutableArray new];
    L.constraintOwners = [NSMutableArray new];
    L.awake = [NSMutableArray new];

    L.objects[[vcNode a:@"id"]] = vc;

    UIView *root = nil;
    VLNode *rootNode = [vcNode childWithKey:@"view"];
    VLConfigureNavigationItem([vcNode childWithKey:@"navigationItem"], vc.navigationItem, L);

    // Top-level scene objects other than the controller (loose views used only through outlets).
    VLNode *objects = vcNode.parent;
    NSMutableArray *topLevel = [NSMutableArray new];
    for (VLNode *o in objects.children) {
        if (o == vcNode || [o.tag isEqualToString:@"placeholder"]) continue;
        if ([o.tag isEqualToString:@"navigationItem"]) {
            UINavigationItem *ni = [UINavigationItem new];
            VLConfigureNavigationItem(o, ni, L);
            [topLevel addObject:ni];
        } else {
            [topLevel addObject:VLMakeView(o, L)];
        }
    }

    if (rootNode) {
        root = VLMakeView(rootNode, L);
        // The storyboard's frame is only its design canvas. Controllers copy their view's size in
        // viewDidLoad, so it has to be the real size by then. Done after the subviews exist, so that their
        // autoresizing masks adjust them to it.
        root.frame = VLContainerBounds();
        root.autoresizingMask = UIViewAutoresizingFlexibleWidth | UIViewAutoresizingFlexibleHeight;
        if ([vc isKindOfClass:[UICollectionViewController class]] && [root isKindOfClass:[UICollectionView class]]) {
            // MainFrameViewController clears self.view and re-adds self.collectionView to it, so the
            // two must differ: self.view is a container and the storyboard's collection view its child.
            // setCollectionView: adds the child itself once the controller's view is loaded.
            UIView *container = [[UIView alloc] initWithFrame:root.frame];
            container.autoresizingMask = root.autoresizingMask;
            container.backgroundColor = root.backgroundColor;
            vc.view = container;
            ((UICollectionViewController *)vc).collectionView = (UICollectionView *)root;
            VLLog(@"collection controller: view=%@ collectionView=%@", vc.view.class, ((UICollectionViewController *)vc).collectionView.class);
        } else {
            vc.view = root;
        }
    } else {
        vc.view = [UIView new];
    }

    // These are nil until the controller has its view.
    for (VLNode *g in [vcNode child:@"layoutGuides"].children) {
        if ([g a:@"id"]) L.objects[[g a:@"id"]] = [[g a:@"type"] isEqualToString:@"top"] ? (id)vc.topLayoutGuide : (id)vc.bottomLayoutGuide;
    }

    VLAddConstraints(L);
    if ([vcNode child:@"connections"]) VLConnect(vcNode, L);
    for (VLNode *owner in L.withConnections) VLConnect(owner, L);
    for (id o in L.awake) [o awakeFromNib];

    // Nib top-level objects stay alive through the controller.
    objc_setAssociatedObject(vc, kObjectsKey, topLevel, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
}

#pragma mark - Scene objects

static void VLRunLoadView(UIViewController *self, VLNode *node) {
    VLLog(@"loadView %@", [self class]);
    @try {
        VLLoadSceneView(self, node);
    } @catch (NSException *e) {
        VLLog(@"loadView %@ threw %@: %@\n%@", [self class], e.name, e.reason, e.callStackSymbols);
        @throw;
    }
    VLLog(@"loadView %@ done", [self class]);
}

// System controllers such as UICollectionViewController and GCEventViewController have their own
// loadView, so hooking UIViewController alone misses them. Find whichever class supplies loadView
// for cls and hook it, unless that's app code (SWRevealViewController builds its own view on purpose).
static void VLHookLoadViewFor(Class cls) {
    static NSMutableSet *hooked;
    if (!hooked) hooked = [NSMutableSet new];
    if ([cls isSubclassOfClass:[UINavigationController class]]) return;
    const char *appImage = class_getImageName([VLStoryboard class]);
    for (Class k = cls; k && k != [UIViewController class]; k = class_getSuperclass(k)) {
        unsigned int count = 0;
        Method *methods = class_copyMethodList(k, &count);
        Method own = NULL;
        for (unsigned int i = 0; i < count; i++) {
            if (method_getName(methods[i]) == @selector(loadView)) own = methods[i];
        }
        free(methods);
        if (!own) continue;
        const char *image = class_getImageName(k);
        if ((image && appImage && !strcmp(image, appImage)) || [hooked containsObject:k]) return;
        [hooked addObject:k];
        VLLog(@"hooking loadView of %@ for %@", k, cls);
        __block IMP orig = NULL;
        IMP replacement = imp_implementationWithBlock(^(UIViewController *self) {
            VLNode *node = objc_getAssociatedObject(self, kSceneKey);
            if (node) VLRunLoadView(self, node);
            else ((void (*)(id, SEL))orig)(self, @selector(loadView));
        });
        orig = method_setImplementation(own, replacement);
        return;
    }
}

@implementation VLStoryboard

+ (instancetype)boardNamed:(NSString *)name {
    static NSMutableDictionary *cache;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ cache = [NSMutableDictionary new]; });
    @synchronized (cache) {
        VLStoryboard *sb = cache[name];
        if (sb) return sb;
        NSString *path = [[NSBundle mainBundle] pathForResource:name ofType:@"storyboard" inDirectory:@"Storyboards"];
        NSData *data = path ? [NSData dataWithContentsOfFile:path] : nil;
        if (!data) {
            [NSException raise:NSInvalidArgumentException format:@"Could not find a storyboard named '%@'", name];
        }
        VLParser *p = [VLParser new];
        NSXMLParser *xml = [[NSXMLParser alloc] initWithData:data];
        xml.delegate = p;
        [xml parse];
        sb = [self alloc];
        sb.doc = p.root;
        sb.scenesByObjectId = [NSMutableDictionary new];
        for (VLNode *scene in [p.root child:@"scenes"].children) {
            for (VLNode *o in [scene child:@"objects"].children) {
                if ([o a:@"sceneMemberID"] && [[o a:@"sceneMemberID"] isEqualToString:@"viewController"]) sb.scenesByObjectId[[o a:@"id"]] = o;
            }
        }
        cache[name] = sb;
        return sb;
    }
}

- (UIViewController *)makeViewController:(VLNode *)node {
    UIViewController *vc;
    NSString *tag = node.tag;
    Class dflt = [tag isEqualToString:@"navigationController"] ? [UINavigationController class] : [UIViewController class];
    Class cls = VLClass(node, dflt);
    // Custom controllers may implement only initWithCoder: (Swift's required init?(coder:)), which
    // an empty archive satisfies. Stock UIKit containers can reject that archive, so they use -init.
    VLHookLoadViewFor(cls);
    if ([cls isSubclassOfClass:[UICollectionViewController class]]) {
        // Its collectionViewLayout comes from the archive in a real storyboard, and the app reads it.
        vc = [[cls alloc] initWithCollectionViewLayout:VLFlowLayout([node childWithKey:@"view"])];
    } else if ([node a:@"customClass"]) {
        NSKeyedArchiver *ar = [[NSKeyedArchiver alloc] initRequiringSecureCoding:NO];
        [ar finishEncoding];
        NSKeyedUnarchiver *un = [[NSKeyedUnarchiver alloc] initForReadingFromData:ar.encodedData error:nil];
        un.requiresSecureCoding = NO;
        @try {
            vc = [[cls alloc] initWithCoder:un];
        } @catch (NSException *e) {
            VLLog(@"%@ initWithCoder threw: %@; retrying with init", cls, e.reason);
        }
        [un finishDecoding];
    }
    if (!vc) vc = [[cls alloc] init];
    VLLog(@"created %@ (%@) -> %@", [node a:@"id"], [node a:@"customClass"] ?: tag, vc);

    objc_setAssociatedObject(vc, kSceneKey, node, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    objc_setAssociatedObject(vc, kBoardKey, self, OBJC_ASSOCIATION_RETAIN_NONATOMIC);

    // A real storyboard decodes the navigation item with the controller, before any view loads.
    // MainFrameViewController redeclares navigationItem as a weak outlet, so without this it stays
    // nil, and pushing the controller throws inside UIKit. The association keeps the item alive.
    VLNode *itemNode = [node childWithKey:@"navigationItem"];
    if (itemNode) {
        VLLoad *temp = [VLLoad new];
        temp.objects = [NSMutableDictionary new];
        temp.withConnections = [NSMutableArray new];
        if (!vc.navigationItem) {
            UINavigationItem *item = [UINavigationItem new];
            objc_setAssociatedObject(vc, kNavItemKey, item, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
            [vc setValue:item forKey:@"navigationItem"];
        }
        VLConfigureNavigationItem(itemNode, vc.navigationItem, temp);
    }

    NSString *s;
    if ((s = [node a:@"modalPresentationStyle"])) {
        vc.modalPresentationStyle = VLEnum(s, @{@"fullScreen": @(UIModalPresentationFullScreen), @"pageSheet": @(UIModalPresentationPageSheet),
                                                @"formSheet": @(UIModalPresentationFormSheet), @"overFullScreen": @(UIModalPresentationOverFullScreen),
                                                @"overCurrentContext": @(UIModalPresentationOverCurrentContext), @"currentContext": @(UIModalPresentationCurrentContext)},
                                           UIModalPresentationAutomatic);
    }
    if ((s = [node a:@"modalTransitionStyle"])) {
        vc.modalTransitionStyle = VLEnum(s, @{@"crossDissolve": @(UIModalTransitionStyleCrossDissolve), @"flipHorizontal": @(UIModalTransitionStyleFlipHorizontal),
                                              @"partialCurl": @(UIModalTransitionStylePartialCurl)}, UIModalTransitionStyleCoverVertical);
    }

    if ([vc isKindOfClass:[UINavigationController class]]) {
        UINavigationController *nav = (UINavigationController *)vc;
        VLNode *bar = [node childWithKey:@"navigationBar"];
        if (bar) {
            if ([[bar a:@"barStyle"] isEqualToString:@"black"]) nav.navigationBar.barStyle = UIBarStyleBlack;
            if ([bar a:@"translucent"]) nav.navigationBar.translucent = [bar yes:@"translucent"];
        }
        for (VLNode *c in [node child:@"connections"].children) {
            if ([c.tag isEqualToString:@"segue"] && [[c a:@"relationship"] isEqualToString:@"rootViewController"]) {
                VLNode *dest = self.scenesByObjectId[[c a:@"destination"]];
                nav.viewControllers = @[[self makeViewController:dest]];
            }
        }
    }
    [vc awakeFromNib];
    return vc;
}

- (UIViewController *)instantiateInitialViewController {
    VLNode *n = self.scenesByObjectId[[self.doc a:@"initialViewController"]];
    return n ? [self makeViewController:n] : nil;
}

- (UIViewController *)instantiateViewControllerWithIdentifier:(NSString *)identifier {
    for (VLNode *n in self.scenesByObjectId.allValues) {
        if ([[n a:@"storyboardIdentifier"] isEqualToString:identifier]) return [self makeViewController:n];
    }
    [NSException raise:NSInvalidArgumentException format:@"Storyboard doesn't contain a view controller with identifier '%@'", identifier];
    return nil;
}

@end

#pragma mark - Swizzles

static void VLSwizzleInstance(Class c, SEL sel, IMP imp, IMP *orig) {
    Method m = class_getInstanceMethod(c, sel);
    *orig = method_setImplementation(m, imp);
}

static IMP gOrigLoadView, gOrigStoryboard, gOrigPerformSegue;

static void VL_loadView(UIViewController *self, SEL _cmd) {
    VLNode *node = objc_getAssociatedObject(self, kSceneKey);
    // Controllers that override loadView (SWRevealViewController) never reach this.
    if (node && ![self isKindOfClass:[UINavigationController class]]) {
        VLRunLoadView(self, node);
        return;
    }
    ((void (*)(id, SEL))gOrigLoadView)(self, _cmd);
}

static UIStoryboard *VL_storyboard(UIViewController *self, SEL _cmd) {
    UIStoryboard *sb = objc_getAssociatedObject(self, kBoardKey);
    if (sb) return sb;
    return ((UIStoryboard * (*)(id, SEL))gOrigStoryboard)(self, _cmd);
}

static void VL_performSegueImpl(UIViewController *self, NSString *identifier, id sender);

static void VL_performSegue(UIViewController *self, SEL _cmd, NSString *identifier, id sender) {
    VLLog(@"segue %@ from %@", identifier, [self class]);
    @try {
        VL_performSegueImpl(self, identifier, sender);
    } @catch (NSException *e) {
        // SWRevealViewController swallows these, which leaves a silent black screen.
        VLLog(@"segue %@ threw %@: %@\n%@", identifier, e.name, e.reason, e.callStackSymbols);
        @throw;
    }
}

static void VL_performSegueImpl(UIViewController *self, NSString *identifier, id sender) {
    VLNode *node = objc_getAssociatedObject(self, kSceneKey);
    VLStoryboard *board = objc_getAssociatedObject(self, kBoardKey);
    for (VLNode *c in [node child:@"connections"].children) {
        if (![c.tag isEqualToString:@"segue"] || ![[c a:@"identifier"] isEqualToString:identifier]) continue;
        UIViewController *dest = [board makeViewController:board.scenesByObjectId[[c a:@"destination"]]];
        Class segCls = [c a:@"customClass"] ? NSClassFromString([c a:@"customClass"]) : [UIStoryboardSegue class];
        NSString *kind = [c a:@"kind"];
        UIStoryboardSegue *seg;
        if ([kind isEqualToString:@"custom"]) {
            seg = [[segCls alloc] initWithIdentifier:identifier source:self destination:dest];
        } else {
            UIViewController *src = self;
            BOOL push = [kind isEqualToString:@"push"] || [kind isEqualToString:@"show"];
            seg = [UIStoryboardSegue segueWithIdentifier:identifier source:src destination:dest performHandler:^{
                if (push && src.navigationController) [src.navigationController pushViewController:dest animated:YES];
                else [src presentViewController:dest animated:YES completion:nil];
            }];
        }
        [self prepareForSegue:seg sender:sender];
        [seg perform];
        return;
    }
    [NSException raise:NSInvalidArgumentException format:@"Receiver (%@) has no segue with identifier '%@'", self, identifier];
}

@interface UIStoryboard (VLLoad)
@end
@implementation UIStoryboard (VLLoad)
+ (UIStoryboard *)vl_storyboardWithName:(NSString *)name bundle:(NSBundle *)bundle {
    return [VLStoryboard boardNamed:name];
}
+ (void)load {
    method_exchangeImplementations(class_getClassMethod(self, @selector(storyboardWithName:bundle:)),
                                   class_getClassMethod(self, @selector(vl_storyboardWithName:bundle:)));
    Class vc = [UIViewController class];
    VLSwizzleInstance(vc, @selector(loadView), (IMP)VL_loadView, &gOrigLoadView);
    VLSwizzleInstance(vc, @selector(storyboard), (IMP)VL_storyboard, &gOrigStoryboard);
    VLSwizzleInstance(vc, @selector(performSegueWithIdentifier:sender:), (IMP)VL_performSegue, &gOrigPerformSegue);

    // Periodic snapshot of what's actually on screen, for diagnosing blank UI without a debugger.
    for (int i = 0; i < 3; i++) {
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)((2 + i * 4) * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
            for (UIScene *sc in UIApplication.sharedApplication.connectedScenes) {
                if (![sc isKindOfClass:[UIWindowScene class]]) continue;
                for (UIWindow *w in ((UIWindowScene *)sc).windows) {
                    VLLog(@"window %@ hidden=%d root=%@", NSStringFromCGRect(w.frame), w.hidden, w.rootViewController);
                    if (w.rootViewController) {
                        VLLog(@"controllers:\n%@", [w.rootViewController performSelector:NSSelectorFromString(@"_printHierarchy")]);
                        VLLog(@"views:\n%@", [w performSelector:NSSelectorFromString(@"recursiveDescription")]);
                    }
                }
            }
        });
    }
}
@end
