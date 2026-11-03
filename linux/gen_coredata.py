#!/usr/bin/env python3
"""momc replacement: emit Xcode-style NSManagedObject classes and a programmatic model.

Usage: gen_coredata.py <model.xcdatamodeld> <outdir>
Writes <Entity>+CoreDataClass.{h,m}, <Entity>+CoreDataProperties.{h,m}, VLCoreDataModel.m.
The shim swizzles +[NSManagedObjectModel mergedModelFromBundles:] to return VLBuildManagedObjectModel().
"""
import os
import plistlib
import sys
import xml.etree.ElementTree as ET

TYPES = {  # model type -> (scalar ObjC, object ObjC, NSAttributeType, default literal format)
    'Boolean': ('BOOL', 'NSNumber', 'NSBooleanAttributeType', 'bool'),
    'Integer 16': ('int16_t', 'NSNumber', 'NSInteger16AttributeType', 'num'),
    'Integer 32': ('int32_t', 'NSNumber', 'NSInteger32AttributeType', 'num'),
    'Integer 64': ('int64_t', 'NSNumber', 'NSInteger64AttributeType', 'num'),
    'Float': ('float', 'NSNumber', 'NSFloatAttributeType', 'num'),
    'Double': ('double', 'NSNumber', 'NSDoubleAttributeType', 'num'),
    'String': (None, 'NSString', 'NSStringAttributeType', 'str'),
    'Binary': (None, 'NSData', 'NSBinaryDataAttributeType', None),
    'Date': (None, 'NSDate', 'NSDateAttributeType', None),
}


def cstr(s):
    return '@"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def write_if_changed(path, text):
    if os.path.exists(path) and open(path).read() == text:
        return
    with open(path, 'w') as f:
        f.write(text)


def main(modeld, out):
    os.makedirs(out, exist_ok=True)
    with open(f'{modeld}/.xccurrentversion', 'rb') as f:
        current = plistlib.load(f)['_XCCurrentVersionName']
    root = ET.parse(f'{modeld}/{current}/contents').getroot()
    entities = root.findall('entity')

    for e in entities:
        name = e.get('name')
        cls = e.get('representedClassName') or name
        rels = e.findall('relationship')
        fwd = sorted({r.get('destinationEntity') for r in rels})
        write_if_changed(f'{out}/{cls}+CoreDataClass.h',
                         '#import <Foundation/Foundation.h>\n#import <CoreData/CoreData.h>\n'
                         + ''.join(f'@class {d};\n' for d in fwd)
                         + f'NS_ASSUME_NONNULL_BEGIN\n@interface {cls} : NSManagedObject\n@end\nNS_ASSUME_NONNULL_END\n'
                         + f'#import "{cls}+CoreDataProperties.h"\n')
        write_if_changed(f'{out}/{cls}+CoreDataClass.m',
                         f'#import "{cls}+CoreDataClass.h"\n@implementation {cls}\n@end\n')
        props, dyn, accessors = [], [], []
        for a in e.findall('attribute'):
            n, t = a.get('name'), a.get('attributeType')
            scalar, obj, _, _ = TYPES[t]
            dyn.append(n)
            if a.get('usesScalarValueType') == 'YES' and scalar:
                props.append(f'@property (nonatomic) {scalar} {n};')
            else:
                # Xcode's generated ObjC marks every object attribute nullable, whatever the model says.
                nb = 'nullable, '
                sem = 'copy' if obj in ('NSString', 'NSData', 'NSNumber', 'NSDate') else 'strong'
                props.append(f'@property ({nb}nonatomic, {sem}) {obj} *{n};')
        for r in rels:
            n, d = r.get('name'), r.get('destinationEntity')
            dyn.append(n)
            if r.get('toMany') == 'YES':
                props.append(f'@property (nullable, nonatomic, retain) NSSet<{d} *> *{n};')
                cap = n[0].upper() + n[1:]
                accessors.append(f'''@interface {cls} (CoreDataGeneratedAccessors_{cap})
- (void)add{cap}Object:({d} *)value;
- (void)remove{cap}Object:({d} *)value;
- (void)add{cap}:(NSSet<{d} *> *)values;
- (void)remove{cap}:(NSSet<{d} *> *)values;
@end''')
            else:
                props.append(f'@property (nullable, nonatomic, retain) {d} *{n};')
        nl = '\n'
        write_if_changed(f'{out}/{cls}+CoreDataProperties.h',
                         f'''#import "{cls}+CoreDataClass.h"
NS_ASSUME_NONNULL_BEGIN
@interface {cls} (CoreDataProperties)
+ (NSFetchRequest<{cls} *> *)fetchRequest NS_SWIFT_NAME(fetchRequest());
{nl.join(props)}
@end
{nl.join(accessors)}
NS_ASSUME_NONNULL_END
''')
        write_if_changed(f'{out}/{cls}+CoreDataProperties.m',
                         f'''#import "{cls}+CoreDataProperties.h"
@implementation {cls} (CoreDataProperties)
+ (NSFetchRequest<{cls} *> *)fetchRequest {{
    return [NSFetchRequest fetchRequestWithEntityName:@"{name}"];
}}
{nl.join('@dynamic ' + d + ';' for d in dyn)}
@end
''')

    # Programmatic model
    b = ['#import <CoreData/CoreData.h>', '', 'NSManagedObjectModel *VLBuildManagedObjectModel(void) {',
         '    NSManagedObjectModel *model = [NSManagedObjectModel new];',
         '    NSMutableDictionary *E = [NSMutableDictionary new];',
         '    NSMutableDictionary *R = [NSMutableDictionary new];',
         '    NSMutableArray *props; NSAttributeDescription *a; NSRelationshipDescription *r; NSEntityDescription *e;']
    for e in entities:
        name = e.get('name')
        b += [f'    e = [NSEntityDescription new]; e.name = {cstr(name)}; e.managedObjectClassName = {cstr(e.get("representedClassName") or name)};',
              f'    E[{cstr(name)}] = e; props = [NSMutableArray new];']
        for a in e.findall('attribute'):
            t = a.get('attributeType')
            _, _, nstype, fmt = TYPES[t]
            b.append(f'    a = [NSAttributeDescription new]; a.name = {cstr(a.get("name"))}; a.attributeType = {nstype}; a.optional = {"YES" if a.get("optional") == "YES" else "NO"};')
            dv = a.get('defaultValueString')
            if dv is not None:
                if fmt == 'bool':
                    b.append(f'    a.defaultValue = @{dv};')
                elif fmt == 'num':
                    b.append(f'    a.defaultValue = @({dv});')
                elif fmt == 'str':
                    b.append(f'    a.defaultValue = {cstr(dv)};')
            b.append('    [props addObject:a];')
        for r in e.findall('relationship'):
            key = f'{name}.{r.get("name")}'
            many = r.get('toMany') == 'YES'
            rule = {'Nullify': 'NSNullifyDeleteRule', 'Cascade': 'NSCascadeDeleteRule', 'Deny': 'NSDenyDeleteRule'}.get(r.get('deletionRule'), 'NSNoActionDeleteRule')
            b.append(f'    r = [NSRelationshipDescription new]; r.name = {cstr(r.get("name"))}; r.optional = {"YES" if r.get("optional") == "YES" else "NO"};'
                     f' r.deleteRule = {rule}; r.minCount = 0; r.maxCount = {"0" if many else "1"};')
            b.append(f'    R[{cstr(key)}] = r; [props addObject:r];')
        b.append('    e.properties = props;')
    for e in entities:
        name = e.get('name')
        for r in e.findall('relationship'):
            key, dest = f'{name}.{r.get("name")}', r.get('destinationEntity')
            inv = f'{r.get("inverseEntity")}.{r.get("inverseName")}'
            b.append(f'    ((NSRelationshipDescription *)R[{cstr(key)}]).destinationEntity = E[{cstr(dest)}];')
            b.append(f'    ((NSRelationshipDescription *)R[{cstr(key)}]).inverseRelationship = R[{cstr(inv)}];')
    b += ['    model.entities = E.allValues;', '    return model;', '}', '']
    write_if_changed(f'{out}/VLCoreDataModel.m', '\n'.join(b))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
