package handler

import "testing"

func TestNewGuidesHonoursConfiguredLinks(t *testing.T) {
	guides := NewGuides(
		GuideLinkOption{Label: "图文教程", URL: "https://guides.example.com/ccswitch"},
		GuideLinkOption{Label: "DSH 接入图文教程", URL: "https://guides.example.com/dsh"},
		GuideLinkOption{Label: "下载", URL: "https://guides.example.com/qoder"},
		GuideLinkOption{Label: "下载", URL: "https://guides.example.com/ccswitch-app"},
	)
	for name, guide := range map[string]*GuideLink{
		"ccswitch":          guides.CCSwitch,
		"dsh":               guides.DSH,
		"qoder":             guides.Qoder,
		"ccswitch_download": guides.CCSwitchDownload,
	} {
		if guide == nil {
			t.Fatalf("expected %s guide", name)
		}
		if guide.Label == "" || guide.URL == "" {
			t.Fatalf("%s guide = %+v", name, guide)
		}
	}
	if guides.DSH.URL != "https://guides.example.com/dsh" {
		t.Fatalf("dsh url = %q", guides.DSH.URL)
	}
}

func TestNewGuidesDropsEmptyURL(t *testing.T) {
	guides := NewGuides(
		GuideLinkOption{Label: "图文教程", URL: "  "},
		GuideLinkOption{},
		GuideLinkOption{URL: "\t"},
		GuideLinkOption{},
	)
	if guides.CCSwitch != nil || guides.DSH != nil || guides.Qoder != nil || guides.CCSwitchDownload != nil {
		t.Fatalf("expected no guides, got %+v", guides)
	}
}

func TestNewGuidesAllowsEmptyLabel(t *testing.T) {
	guides := NewGuides(GuideLinkOption{URL: "https://guides.example.com/ccswitch"}, GuideLinkOption{}, GuideLinkOption{}, GuideLinkOption{})
	if guides.CCSwitch == nil || guides.CCSwitch.Label != "" {
		t.Fatalf("expected guide with empty label, got %+v", guides.CCSwitch)
	}
}
