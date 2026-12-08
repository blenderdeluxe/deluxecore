// Sonda: que limites reporta realmente la GPU (mismos headers que el motor).
#include <cstdio>
#include <vulkan/vulkan.h>

int main() {
  VkInstance inst{};
  VkApplicationInfo ai{VK_STRUCTURE_TYPE_APPLICATION_INFO};
  ai.apiVersion = VK_API_VERSION_1_1;
  VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
  ci.pApplicationInfo = &ai;
  if (vkCreateInstance(&ci, nullptr, &inst) != VK_SUCCESS) return 1;
  uint32_t n = 0;
  vkEnumeratePhysicalDevices(inst, &n, nullptr);
  VkPhysicalDevice devs[8]{};
  if (n > 8) n = 8;
  vkEnumeratePhysicalDevices(inst, &n, devs);
  for (uint32_t i = 0; i < n; i++) {
    VkPhysicalDeviceProperties p{};
    vkGetPhysicalDeviceProperties(devs[i], &p);
    std::printf("%s\n  SSBO/stage %u  samplers/stage %u  img2D %u\n",
                p.deviceName, p.limits.maxPerStageDescriptorStorageBuffers,
                p.limits.maxPerStageDescriptorSamplers, p.limits.maxImageDimension2D);
  }
  vkDestroyInstance(inst, nullptr);
  return 0;
}
