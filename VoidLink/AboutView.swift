//
//  AboutView.swift
//  VoidLink
//
//  Created by True砖家 on 5/18/25.
//  Copyright © 2025 True砖家 @ Bilibili. All rights reserved.
//


import SwiftUI

@available(iOS 13.0, *)
private extension View {
    @ViewBuilder
    func paddingWhenNotTVOS() -> some View {
        if !PublicUtils.isTVOS {
            self.padding()
        } else {
            self
        }
    }
}

@available(iOS 13.0, *)

public struct AboutView: View {
    @Environment(\.presentationMode) var presentationMode
    
    public var iconSize: CGFloat = PublicUtils.isTVOS ? 150 : 96

    public var aboutVC:UIViewController

    private var accent: Color { Color(ThemeManager.appPrimaryColor) }

    public var body: some View {
        VStack(spacing: PublicUtils.isTVOS ? 15 : 8) {
            Image(uiImage: UIImage(named: "AppIconMedium") ?? UIImage())
                .resizable()
                .frame(width: iconSize, height: iconSize)
                .clipShape(RoundedRectangle(cornerRadius: iconSize * 0.225, style: .continuous))

            Text(Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "Orbit")
                .font(PublicUtils.isTVOS ? .title3 : .title)
                .bold()
                .padding(.top, 6)

            Text("A Moonlight fork")
                .font(.subheadline)
                .foregroundColor(accent)

            if let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String {
                Text("Version \(version)")
                    .font(.caption)
                    .foregroundColor(.gray)
            }

            Text("Built on VoidLink by True砖家 and contributors, and on Moonlight by the Moonlight Stream team.")
                .multilineTextAlignment(.center)
                .font(.footnote)
                .foregroundColor(.secondary)
                .lineLimit(nil)
                .frame(maxWidth: PublicUtils.isTVOS ? 760 : 420)
                .padding(.top, 10)

            if #available(iOS 14.0, tvOS 14.0, *), !PublicUtils.isTVOS {
                HStack(spacing: 24) {
                    Link("Moonlight", destination: URL(string: "https://github.com/moonlight-stream/moonlight-ios")!)
                    Link("VoidLink", destination: URL(string: "https://github.com/The-Fried-Fish/VoidLink-previously-moonlight-zwm")!)
                }
                .font(.footnote.weight(.semibold))
                .accentColor(accent)
                .padding(.top, 4)
            }

            Button(action: { aboutVC.dismiss(animated: true) }) {
                Text(LocalizationHelper.localizedString(forKey: "OK"))
                    .font(.body.weight(.semibold))
                    .frame(minWidth: 120)
                    .padding(.vertical, 12)
                    .background(accent)
                    .foregroundColor(.white)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
            .padding(.top, 16)
        }
        .padding(24)
    }
}
