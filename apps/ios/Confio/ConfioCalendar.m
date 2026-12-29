#import <React/RCTBridgeModule.h>
@interface RCT_EXTERN_MODULE(ConfioCalendar, NSObject)
RCT_EXTERN_METHOD(permissionStatus:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(requestAccess:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(listCalendars:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(listEvents:(NSArray *)calendarIds from:(double)from until:(double)until resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
@end

// Document import is independent of calendar permissions.
#import <UIKit/UIKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <React/RCTUtils.h>
@interface FioDocuments : NSObject <RCTBridgeModule, UIDocumentPickerDelegate>
@property(nonatomic,copy) RCTPromiseResolveBlock finish;
@end
@implementation FioDocuments
RCT_EXPORT_MODULE()
+ (BOOL)requiresMainQueueSetup { return YES; }
- (dispatch_queue_t)methodQueue { return dispatch_get_main_queue(); }
RCT_EXPORT_METHOD(pickLedger:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject) {
  UIViewController *host = RCTPresentedViewController();
  if (!host || self.finish) { reject(@"BUSY",@"Cannot open document picker",nil); return; }
  self.finish = resolve;
  UIDocumentPickerViewController *picker = [[UIDocumentPickerViewController alloc]
    initForOpeningContentTypes:@[UTTypeXML,UTTypeCommaSeparatedText,UTTypePlainText] asCopy:NO];
  picker.delegate = self;
  picker.modalPresentationStyle = UIModalPresentationFullScreen;
  [host presentViewController:picker animated:YES completion:nil];
}
- (void)documentPickerWasCancelled:(UIDocumentPickerViewController *)controller {
  if (self.finish) self.finish([NSNull null]);
  self.finish = nil;
}
- (void)documentPicker:(UIDocumentPickerViewController *)controller didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls {
  NSURL *url = urls.firstObject;
  RCTPromiseResolveBlock resolve = self.finish;
  self.finish = nil;
  if (!resolve) return;
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
    BOOL scoped = [url startAccessingSecurityScopedResource];
    __block NSString *encoded = @"";
    if (url.isFileURL) {
      [[[NSFileCoordinator alloc] initWithFilePresenter:nil] coordinateReadingItemAtURL:url options:0 error:nil
        byAccessor:^(NSURL *file){
          NSFileHandle *handle = [NSFileHandle fileHandleForReadingFromURL:file error:nil];
          NSData *data = [handle readDataUpToLength:524289 error:nil];
          if (data.length && data.length <= 524288) encoded = [data base64EncodedStringWithOptions:0];
          [handle closeFile];
        }];
    }
    if (scoped) [url stopAccessingSecurityScopedResource];
    resolve(encoded);
  });
}
@end
